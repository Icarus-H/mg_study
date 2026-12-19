"""Public retrieval only. Internal documents are never part of this index."""

import csv
import logging
import os
import re
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import JSON, Column, DateTime, Integer, String, Text, select

from ..main import admin, ok, trusted
from ..models import Base, now
from ..quality_codex.service import clean
from ..schemas.contracts import Input

KB = Path(__file__).resolve().parents[3] / "dify" / "wenhao" / "kb"
logger = logging.getLogger(__name__)


class Faq(Base):
    __tablename__ = "faq_item"
    id = Column(Integer, primary_key=True)
    category = Column(String(64))
    question = Column(String(512))
    keywords = Column(JSON)
    answer = Column(Text)
    source_type = Column(String(16), default="manual")
    confidence = Column(Integer, default=100)
    status = Column(Integer, default=1)
    hit_count = Column(Integer, default=0)


class Revision(Base):
    __tablename__ = "wh_faq_revision"
    id = Column(Integer, primary_key=True)
    faq_id = Column(Integer, index=True)
    version = Column(Integer)
    editor = Column(Integer)
    value = Column(JSON)
    created = Column(DateTime, default=now)


class Edit(Input):
    category: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=2, max_length=512)
    answer: str = Field(min_length=1, max_length=3800)
    keywords: list[str] = Field(default=[], max_length=60)
    status: bool = True
    version: int = 0


class Query(Input):
    question: str = Field(min_length=1, max_length=1000)


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def item(f, version):
    return {
        "id": f.id,
        "category": clean(f.category),
        "question": clean(f.question),
        "answer": clean(f.answer),
        "keywords": [clean(k) for k in f.keywords or []],
        "status": bool(f.status),
        "version": version,
        "hits": f.hit_count,
    }


def save(db, row, values, editor, version):
    for k, v in values.items():
        setattr(row, k, v)
    db.add(row)
    db.flush()
    db.add(Revision(faq_id=row.id, version=version, editor=editor, value=values))
    return item(row, version)


def import_master(db, editor=0):
    seen = set(db.scalars(select(Faq.question)))
    seen.update(
        v["question"] for v in db.scalars(select(Revision.value).filter_by(version=1))
    )
    count = 0
    for row in csv_rows(KB / "faq/faq_master_v1.csv"):
        if row["standard_question"] in seen:
            continue
        seen.add(row["standard_question"])
        keys = (row["similar_questions"] + "|" + row["keywords"]).split("|")
        save(
            db,
            Faq(),
            {
                "question": row["standard_question"],
                "answer": row["answer"],
                "category": row["category"],
                "keywords": list(dict.fromkeys(filter(None, keys))),
                "status": row["status"] == "启用",
            },
            editor,
            1,
        )
        count += 1
    return count


def norm(text):
    return re.sub(r"[^\w+.]", "", text.casefold()).strip(".")


def version_of(db, id):
    return (
        db.scalar(
            select(Revision.version)
            .filter_by(faq_id=id)
            .order_by(Revision.id.desc())
            .limit(1)
        )
        or 0
    )


def match(db, query):
    q = norm(query)
    if not q or len(q) > 160:
        return None
    scores = []
    for row in db.scalars(
        select(Faq).where(
            Faq.status == 1,
            Faq.source_type == "manual",
            select(Revision.id).where(Revision.faq_id == Faq.id).exists(),
        )
    ):
        best = 0
        for text in [row.question, *(row.keywords or [])]:
            target = norm(text)
            if q == target and (text == row.question or len(q) >= 4):
                best = 1
                break
            if min(len(q), len(target)) < 5 or re.findall(r"\d+", q) != re.findall(
                r"\d+", target
            ):
                continue
            best = max(best, SequenceMatcher(None, q, target).ratio())
        scores.append((best, row))
    scores.sort(key=lambda pair: pair[0], reverse=True)
    if (
        not scores
        or scores[0][0] < 0.84
        or (len(scores) > 1 and scores[0][0] - scores[1][0] < 0.05)
    ):
        return None
    confidence, row = scores[0]
    if re.search(r"账户号码|银行账号|\d{12,}", row.answer):
        return {
            "source": "fallback",
            "answer": "缴费信息请通过官方渠道核对，请选择转人工。",
            "citation": "",
            "score": 0,
        }
    return {
        "source": "faq",
        "answer": clean(row.answer),
        "citation": f"FAQ #{row.id} · v{version_of(db, row.id)} · {clean(row.question)[:120]}",
        "score": round(confidence, 3),
        "faq_id": row.id,
    }


@lru_cache(maxsize=1)
def documents():
    docs = {}
    for row in csv_rows(KB / "kb_catalog_v1.csv"):
        name = row["file"]
        if (
            row["security"] != "对外公开"
            or row["status"] != "启用"
            or not re.fullmatch(r"0[1-5]_[^/\\]+\.md", name)
        ):
            continue
        text = (KB / "rag_md" / name).read_text("utf-8-sig")
        docs[name] = (row, text)
    return docs


def catalog():
    today = now().date()
    return {
        name: (row, text)
        for name, (row, text) in documents().items()
        if date.fromisoformat(row["effective_date"])
        <= today
        <= date.fromisoformat(row["review_date"])
    }


def terms(text):
    text = norm(
        re.sub(
            "请问|想了解|需要|怎么|什么|有哪些|如何|多少|一下|可以|哪些|我想|的",
            "",
            text,
        )
    )
    return {text[i : i + 2] for i in range(len(text) - 1)}


def snippets(text):
    for chunk in re.split(r"(?m)^#{1,5}\s+", text):
        lines = [
            re.sub(r"[*#]", "", line).strip()
            for line in chunk.splitlines()
            if line.strip()
            and not line.startswith(("〔", "版本", "来源", "文档编号"))
            and "密级：" not in line
        ]
        if len(lines) > 1:
            for i in range(1, len(lines), 4):
                yield lines[0], "\n".join(lines[i : i + 5])


def remote(query):
    key = os.getenv("WENHAO_DATASET_KEY")
    ds = os.getenv("WENHAO_PUBLIC_DATASET")
    if not key or not ds or os.getenv("MOCK_BASE_SERVICES", "").lower() == "true":
        return []
    try:
        response = httpx.post(
            os.environ["DIFY_BASE_URL"].rstrip("/") + "/datasets/" + ds + "/retrieve",
            headers={"Authorization": "Bearer " + key},
            json={"query": clean(query)},
            timeout=5,
            trust_env=False,
        )
        response.raise_for_status()
        return [
            (s["document"]["name"], "知识库原文", s["content"])
            for r in response.json()["records"][:6]
            if (s := r["segment"]) and isinstance(s["content"], str)
        ]
    except (KeyError, TypeError, ValueError, httpx.HTTPError):
        logger.warning("远程知识检索不可用，切换本地公开文档")
        return []


def retrieve(query):
    docs = catalog()
    keys = terms(query)
    if len(keys) < 2 or re.search(
        "新人|员工制度|内部|账号|收款|银行|工资|密码|转账", query
    ):
        return None
    hits = []
    candidates = remote(query)
    candidates.extend(
        (name, title, body)
        for name, (_, text) in docs.items()
        for title, body in snippets(text)
    )
    for name, title, body in candidates:
        if name not in docs or any(
            country in query and country not in name for country in ("德国", "新加坡")
        ):
            continue
        row, text = docs[name]
        if title == "知识库原文" and norm(body) not in norm(text):
            continue
        if re.search(r"银行账号|收款人|\d{12,}|内部仅员工", body):
            continue
        sample = body[:650]
        coverage = len(keys & terms(title + sample + row["title"])) / len(keys)
        overlap = len(keys & terms(title + sample))
        if coverage < 0.58 or overlap < 2:
            continue
        rank = coverage + 0.2 * len(keys & terms(title)) / len(keys)
        hits.append(
            (
                rank,
                row["effective_date"],
                {
                    "source": "excerpt",
                    "answer": clean(sample),
                    "citation": clean(
                        row["title"] + " · " + row["version"] + " · " + title[:80]
                    ),
                    "score": round(coverage, 3),
                },
            )
        )
    return max(hits, key=lambda x: x[:2])[2] if hits else None


def lookup(store, query):
    with store.session() as db:
        hit = match(db, query)
    return (
        hit
        or retrieve(query)
        or {
            "source": "fallback",
            "answer": "没有找到足够可靠的公开依据。请补充国家、项目和问题，或选择转人工。",
            "citation": "",
            "score": 0,
        }
    )


def router(store):
    api = APIRouter(prefix="/api/wenhao", tags=["M2-02/07/08"])
    access = trusted("KNOWLEDGE")

    @api.post("/knowledge/search")
    def search(req: Query, _=access):
        return ok(lookup(store, req.question))

    @api.post("/knowledge/preview")
    def test(req: Query, uid=admin):
        return ok(lookup(store, req.question))

    @api.get("/knowledge")
    def listing(uid=admin):
        with store.session() as db:
            versions = {
                r.faq_id: r.version
                for r in db.scalars(select(Revision).order_by(Revision.id))
            }
            return ok(
                {
                    "faq": [
                        item(row, versions.get(row.id, 0))
                        for row in db.scalars(select(Faq).order_by(Faq.id))
                    ],
                    "docs": [
                        {
                            k: row[k]
                            for k in (
                                "title",
                                "version",
                                "effective_date",
                                "review_date",
                            )
                        }
                        for row, _ in documents().values()
                    ],
                }
            )

    @api.get("/faqs/{id}/history")
    def history(id: int, uid=admin):
        with store.session() as db:
            return ok(
                [
                    {
                        "version": r.version,
                        "time": r.created,
                        "editor": r.editor,
                        "question": clean(r.value["question"]),
                        "answer": clean(r.value["answer"]),
                    }
                    for r in db.scalars(
                        select(Revision)
                        .filter_by(faq_id=id)
                        .order_by(Revision.id.desc())
                    )
                ]
            )

    @api.put("/faqs/{id}")
    def edit(id: int, req: Edit, confirm: bool = False, uid=admin):
        fields = req.model_dump(exclude={"version"})
        if any(
            clean(v) != v
            for v in [req.question, req.answer, req.category, *req.keywords]
        ):
            raise HTTPException(422, "请移除联系方式后保存")
        with store.write() as db:
            row = db.get(Faq, id) if id else Faq()
            if not row or req.version != version_of(db, id):
                raise HTTPException(409, "问答已更新，请重新加载")
            if db.scalar(
                select(Faq.id).where(Faq.question == req.question, Faq.id != id)
            ):
                raise HTTPException(409, "已有相同标准问法")
            if not confirm:
                return ok({"preview": fields})
            row.source_type = "manual"
            return ok(save(db, row, fields, uid, req.version + 1))

    return api
