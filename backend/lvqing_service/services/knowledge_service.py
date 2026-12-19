"""M2-01/05 知识库：文档接入、切片、向量化、版本与生效日期、带引用回答。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import AppError
from ..models import KnowledgeBase
from ..utils import now_shanghai
from .doc_loader import DOC_SPECS, DocSpec, collect_chunks
from .embedding import (
    cosine,
    deserialize_vector,
    embed_document,
    embed_query,
    embedding_model_id,
    lexical_overlap,
    serialize_vector,
)

logger = logging.getLogger("lvqing.knowledge")

CATEGORY_ALIASES = {
    "公司信息": "company_info",
    "公司业务": "business",
    "留学政策": "policy",
    "常见问题": "faq",
    "海外生活": "overseas_life",
}

# 员工入职材料归 M3-07 内部指引，不得出现在面向客户的客服 RAG 结果中。
CUSTOMER_EXCLUDED_SOURCES = {"docs/公司信息/公司新人指南.docx"}

COUNTRY_WORDS = ["新加坡", "德国", "马来西亚", "英国", "澳洲", "美国", "日本", "香港"]


class KnowledgeService:
    def __init__(self, settings: Settings, llm_service=None):
        self.settings = settings
        self.llm_service = llm_service
        self.embedding_provider = getattr(settings, "embedding_provider", "hash")
        self.embedding_model_name = getattr(
            settings, "embedding_model_name", "BAAI/bge-small-zh-v1.5"
        )
        self.embedding_cache_dir = Path(
            getattr(settings, "embedding_cache_dir", Path(settings.data_dir) / "models")
        )
        self.embedding_model_id = embedding_model_id(
            self.embedding_provider, self.embedding_model_name
        )
        self._vec_cache: Dict[Tuple[int, str], Any] = {}

    def _embed_document(self, text: str):
        return embed_document(
            text,
            provider=self.embedding_provider,
            model_name=self.embedding_model_name,
            cache_dir=self.embedding_cache_dir,
        )

    def _embed_query(self, text: str):
        return embed_query(
            text,
            provider=self.embedding_provider,
            model_name=self.embedding_model_name,
            cache_dir=self.embedding_cache_dir,
        )

    # ---------------- manifest ----------------
    def _manifest_path(self) -> Path:
        return Path(self.settings.data_dir) / "knowledge_manifest.json"

    def load_manifest(self) -> Dict[str, Any]:
        path = self._manifest_path()
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("documents"), dict):
                    return data
            except Exception:  # noqa: BLE001
                logger.warning("读取 knowledge_manifest.json 失败，使用空 manifest")
        return {"documents": {}}

    def save_manifest(self, manifest: Dict[str, Any]):
        path = self._manifest_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def manifest_public(self) -> Dict[str, Any]:
        return self.load_manifest()

    # ---------------- ingest ----------------
    @staticmethod
    def legacy_source_name(spec: DocSpec) -> str:
        rel = spec.key[len("docs/") :] if spec.key.startswith("docs/") else spec.key
        return rel.replace("/", "__").rsplit(".", 1)[0] + ".txt"

    def _resolve_specs(self, keys: Optional[List[str]] = None) -> List[DocSpec]:
        if not keys:
            return [s for s in DOC_SPECS if (self.settings.repo_root / s.key).is_file()]
        wanted = set(keys)
        out = []
        for s in DOC_SPECS:
            if s.key in wanted or s.title in wanted:
                if (self.settings.repo_root / s.key).is_file():
                    out.append(s)
        return out

    def ingest(
        self,
        db: Session,
        keys: Optional[List[str]] = None,
        version: Optional[str] = None,
        effective_date: Optional[str] = None,
        with_embedding: bool = True,
    ) -> Dict[str, Any]:
        specs = self._resolve_specs(keys)
        if keys and not specs:
            raise AppError(
                "未找到指定的知识文档；请检查 keys 路径，并用 UTF-8 编码发送中文路径",
                code=4001,
            )
        manifest = self.load_manifest()
        results = []
        for spec in specs:
            path = self.settings.repo_root / spec.key
            chunks = collect_chunks(self.settings.repo_root, [spec.key])
            if not chunks:
                continue
            doc = chunks[0]
            file_hash = doc["hash"]
            # 同源旧数据清理（含历史抽取的 txt 命名）
            legacy = self.legacy_source_name(spec)
            db.query(KnowledgeBase).filter(
                KnowledgeBase.source_file.in_([spec.key, legacy])
            ).delete(synchronize_session=False)
            for ch in doc["chunks"]:
                row = KnowledgeBase(
                    category=spec.category,
                    title=ch.title[:255],
                    content=ch.content,
                    source_file=spec.key,
                    chunk_index=ch.index,
                    status=1,
                )
                if with_embedding:
                    row.embedding_vector = serialize_vector(
                        self._embed_document(f"{ch.title}\n{ch.content}"),
                        model_id=self.embedding_model_id,
                    )
                db.add(row)
            db.commit()
            prev = manifest["documents"].get(spec.key, {})
            entry = {
                "source_file": spec.key,
                "title": spec.title,
                "category": spec.category,
                "version": version or prev.get("version") or "v1",
                "effective_date": effective_date
                or prev.get("effective_date")
                or self.settings.knowledge_default_effective_date,
                "hash": file_hash,
                "chunk_count": len(doc["chunks"]),
                "ingested_at": now_shanghai().isoformat(timespec="seconds"),
            }
            manifest["documents"][spec.key] = entry
            results.append(entry)
        if results:
            self.save_manifest(manifest)
        return {
            "ingested_documents": len(results),
            "ingested_chunks": sum(r["chunk_count"] for r in results),
            "documents": results,
        }

    # ---------------- 向量 ----------------
    def _row_vector(self, row: KnowledgeBase, persist: bool = False):
        cache_key = (row.id, self.embedding_model_id)
        if row.id is not None and cache_key in self._vec_cache:
            return self._vec_cache[cache_key]
        vec = deserialize_vector(
            row.embedding_vector, expected_model_id=self.embedding_model_id
        )
        if vec is None:
            vec = self._embed_document(f"{row.title}\n{row.content}")
            if persist:
                row.embedding_vector = serialize_vector(
                    vec, model_id=self.embedding_model_id
                )
        if row.id is not None:
            self._vec_cache[cache_key] = vec
        return vec

    def reindex(self, db: Session) -> Dict[str, Any]:
        rows = db.query(KnowledgeBase).filter(KnowledgeBase.status == 1).all()
        updated = 0
        for row in rows:
            if not (row.title or "").strip() or not (row.content or "").strip():
                continue
            vec = self._embed_document(f"{row.title}\n{row.content}")
            row.embedding_vector = serialize_vector(
                vec, model_id=self.embedding_model_id
            )
            updated += 1
        db.commit()
        self._vec_cache.clear()
        return {
            "reindexed": updated,
            "embedding_model": self.embedding_model_id,
        }

    # ---------------- 检索 ----------------
    def _doc_meta(self, manifest: Dict[str, Any], source_file: str, fallback_category: str) -> Dict[str, str]:
        entry = manifest.get("documents", {}).get(source_file or "")
        if entry:
            return {
                "version": entry.get("version", "v1"),
                "effective_date": entry.get("effective_date", self.settings.knowledge_default_effective_date),
            }
        return {
            "version": "v1",
            "effective_date": self.settings.knowledge_default_effective_date,
        }

    @staticmethod
    def extract_countries(text: str) -> List[str]:
        return [c for c in COUNTRY_WORDS if c in (text or "")]

    def search(
        self,
        db: Session,
        query: str,
        top_k: int = 5,
        category: Optional[str] = None,
        min_score: Optional[float] = None,
        countries: Optional[List[str]] = None,
        boost_country: bool = False,
    ) -> List[Dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return []
        threshold = self.settings.knowledge_min_score if min_score is None else min_score
        qvec = self._embed_query(query)
        manifest = self.load_manifest()
        q_categories = set()
        for alias, code in CATEGORY_ALIASES.items():
            if alias in query:
                q_categories.add(code)
        q_countries = self.extract_countries(query)

        q_lower = query.lower()
        sql = db.query(KnowledgeBase).filter(
            KnowledgeBase.status == 1,
            ~KnowledgeBase.source_file.in_(CUSTOMER_EXCLUDED_SOURCES),
        )
        if category:
            sql = sql.filter(KnowledgeBase.category == category)
        elif q_categories:
            # 查询未限定分类时，若问题明确指向某类文档则只在相关分类内检索；否则全库
            sql = sql.filter(KnowledgeBase.category.in_(list(q_categories) | {"faq"}))
        rows = sql.all()

        scored: List[Dict[str, Any]] = []
        for row in rows:
            if not (row.title or "").strip() or not (row.content or "").strip():
                continue
            text = f"{row.title}\n{row.content}"
            vec = self._row_vector(row)
            sim = cosine(qvec, vec)
            lex = lexical_overlap(query, text)
            score = 0.55 * sim + 0.45 * lex
            # 关键词/实体命中加权
            if any(tok and tok in text for tok in re.split(r"[\s，。？?、,.!！]+", query) if len(tok) >= 2):
                score += 0.06
            if boost_country and q_countries:
                row_countries = self.extract_countries(text)
                if row_countries and not (set(row_countries) & set(q_countries)):
                    score -= 0.08
                elif set(row_countries) & set(q_countries):
                    score += 0.05
            if countries:
                row_countries = self.extract_countries(text)
                if row_countries and not (set(row_countries) & set(countries)):
                    score -= 0.08
            if query.lower() in title_lower(row.title):
                score += 0.04
            if score < threshold:
                continue
            meta = self._doc_meta(manifest, row.source_file, row.category)
            snippet = (row.content or "").strip().replace("\n", " ")
            if len(snippet) > 180:
                snippet = snippet[:180] + "…"
            scored.append(
                {
                    "id": row.id,
                    "category": row.category,
                    "title": row.title,
                    "source_file": row.source_file,
                    "chunk_index": row.chunk_index,
                    "version": meta["version"],
                    "effective_date": meta["effective_date"],
                    "updated_at": row.update_time.isoformat() if row.update_time else None,
                    "score": round(min(max(score, 0.0), 1.0), 4),
                    "snippet": snippet,
                    "content": row.content,
                }
            )
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[: max(1, top_k)]

    def answer(
        self,
        db: Session,
        query: str,
        top_k: int = 3,
        min_score: Optional[float] = None,
    ) -> Dict[str, Any]:
        hits = self.search(db, query, top_k=top_k, min_score=min_score, boost_country=True)
        if not hits:
            return {
                "found": False,
                "answer": "抱歉，知识库中暂未找到与该问题直接相关的信息。您可以换个说法，或转接人工顾问咨询。",
                "citations": [],
                "updated_at": None,
            }
        citations = [
            {
                "id": h["id"],
                "title": h["title"],
                "source_file": h["source_file"],
                "category": h["category"],
                "chunk_index": h["chunk_index"],
                "version": h["version"],
                "effective_date": h["effective_date"],
                "updated_at": h["updated_at"],
                "score": h["score"],
            }
            for h in hits
        ]
        answer_text = ""
        if (
            self.llm_service is not None
            and self.llm_service.is_available(db)
        ):
            context = "\n\n".join(
                f"[{i+1}] {h['title']}\n{h['content']}" for i, h in enumerate(hits)
            )
            prompt = (
                "请严格依据以下知识库内容回答用户问题，不要编造；若资料不足请说明。\n\n"
                f"知识库：\n{context}\n\n用户问题：{query}"
            )
            res = self.llm_service.invoke(
                db,
                "faq",
                [
                    {"role": "system", "content": "你是留学机构客服，回答需准确并引用资料序号。"},
                    {"role": "user", "content": prompt},
                ],
            )
            if res.get("content") and not res.get("degraded"):
                answer_text = res["content"]
        if not answer_text:
            # 抽取式回答：取最高分片段并结构化展示
            top = hits[0]
            answer_text = top["content"].strip()
            if len(answer_text) > 320:
                answer_text = answer_text[:320] + "…"
        latest = max((h["updated_at"] for h in hits if h["updated_at"]), default=None)
        return {
            "found": True,
            "answer": answer_text,
            "citations": citations,
            "updated_at": latest or hits[0]["effective_date"],
            "model_used": "extractive",
        }

    def stats(self, db: Session) -> Dict[str, Any]:
        rows = db.query(KnowledgeBase).filter(KnowledgeBase.status == 1).all()
        by_cat: Dict[str, int] = {}
        no_vec = 0
        ignored_empty = 0
        for r in rows:
            if not (r.title or "").strip() or not (r.content or "").strip():
                ignored_empty += 1
                continue
            by_cat[r.category] = by_cat.get(r.category, 0) + 1
            if r.embedding_vector is None:
                no_vec += 1
        return {
            "total_chunks": len(rows),
            "usable_chunks": len(rows) - ignored_empty,
            "ignored_empty_chunks": ignored_empty,
            "by_category": by_cat,
            "missing_embedding": no_vec,
            "documents": self.load_manifest().get("documents", {}),
        }


def title_lower(title: str) -> str:
    return (title or "").lower()
