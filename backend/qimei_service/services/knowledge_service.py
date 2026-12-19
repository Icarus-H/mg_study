"""学生助手知识检索：提及国家/学校关键字时自动查询数据库并推送。

数据来源全部为齐镁自有表：
- overseas_school_knowledge（院校知识库，默认种子在 ops_service）
- overseas_study_policy（留学政策）
- overseas_life_knowledge（生活知识库）
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import (
    OverseasLifeKnowledge,
    OverseasSchoolKnowledge,
    OverseasStudyPolicy,
    StudentInfo,
)
from services import life_service, evidence

# 国家/地区别名（键为常见说法，值为规范国家名）
COUNTRY_ALIASES: dict[str, str] = {
    "澳洲": "澳大利亚",
    "大马": "马来西亚",
    "港大": "中国香港",
    "香港": "中国香港",
    "坡县": "新加坡",
}

# 生活话题 → 知识库分类
TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "medical": ("医疗", "医院", "看病", "药店", "买药", "医保", "急诊", "就医"),
    "transport": ("交通", "公交", "地铁", "打车", "火车", "出行", "驾照", "高铁"),
    "emergency": ("紧急", "报警", "急救", "求助", "安全", "使领馆"),
    "daily_life": ("生活", "租房", "购物", "做饭", "天气", "银行", "手机卡", "网络", "日常"),
}

_ASIAN = re.compile(r"[A-Za-z0-9]")


def _mentioned(text: str, word: str) -> bool:
    """英文词按词边界匹配，中文直接子串匹配。"""
    if not word:
        return False
    if _ASIAN.search(word):
        pattern = r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])"
        return re.search(pattern, text, flags=re.IGNORECASE) is not None
    return word in text


def school_to_dict(row: OverseasSchoolKnowledge) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "country": row.country,
        "city": row.city,
        "summary": row.summary,
        "content": row.content,
        "keywords": row.keywords,
        "status": bool(row.status),
    }


def _snippet(text: str | None, limit: int = 140) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _known_countries(db: Session) -> list[str]:
    names: set[str] = set(life_service.EMERGENCY_NUMBERS.keys())
    names.update(COUNTRY_ALIASES.values())
    names.update(db.scalars(select(OverseasSchoolKnowledge.country).distinct()).all())
    names.update(db.scalars(select(OverseasStudyPolicy.country).distinct()).all())
    names.update(db.scalars(select(OverseasLifeKnowledge.country).distinct()).all())
    names.discard(None)
    return sorted((str(n) for n in names), key=len, reverse=True)


def detect_countries(db: Session, content: str, student: StudentInfo | None = None) -> list[str]:
    """按显式提及顺序返回规范化国家名（去重）。"""
    text = content or ""
    hits: list[tuple[int, str]] = []

    def _add(index: int, name: str) -> None:
        if name and name not in [h[1] for h in hits]:
            hits.append((index, name))

    # 别名优先
    for alias, canonical in COUNTRY_ALIASES.items():
        pos = text.find(alias)
        if pos >= 0:
            _add(pos, canonical)
    for name in _known_countries(db):
        pos = text.find(name)
        if pos >= 0:
            _add(pos, name)
    hits.sort(key=lambda h: h[0])
    return [name for _, name in hits]


def _school_aliases(row: OverseasSchoolKnowledge) -> list[str]:
    raw = [row.name, *(row.keywords or "").replace(" ", ",").split(",")]
    seen: list[str] = []
    for item in raw:
        value = item.strip()
        if value and value not in seen:
            seen.append(value)
    return seen


def detect_schools(db: Session, content: str) -> list[OverseasSchoolKnowledge]:
    text = content or ""
    rows = db.scalars(
        select(OverseasSchoolKnowledge)
        .where(OverseasSchoolKnowledge.status == 1)
        .order_by(OverseasSchoolKnowledge.id)
    ).all()
    matched: list[tuple[int, OverseasSchoolKnowledge]] = []
    for row in rows:
        positions = [text.find(a) if not _ASIAN.search(a) else -1 for a in _school_aliases(row)]
        ascii_hit = any(_mentioned(text, a) and _ASIAN.search(a) for a in _school_aliases(row))
        pos = min((p for p in positions if p >= 0), default=-1)
        if ascii_hit or pos >= 0:
            where = pos if pos >= 0 else len(text)
            matched.append((where, row))
    matched.sort(key=lambda item: item[0])
    return [row for _, row in matched]


def lookup(db: Session, content: str, student: StudentInfo | None = None) -> dict[str, Any]:
    text = content or ""
    countries = detect_countries(db, text, student)
    schools = detect_schools(db, text)
    school_items = [school_to_dict(row) for row in schools]
    policy = None
    life_items: list[dict[str, Any]] = []

    blocked_category = next(
        (cat for cat, words in TOPIC_KEYWORDS.items() if any(w in text for w in words)),
        None,
    )
    verified = evidence.from_text(db,text,countries,schools)
    if len(countries)==1 and blocked_category and blocked_category!="emergency" and not verified:
        rows=life_service.list_knowledge(db,country=countries[0],category=blocked_category)
        words=[w for w in TOPIC_KEYWORDS[blocked_category] if w in text]
        ranked=[(sum(w in (r["title"]+" "+r["content"]) for w in words),r) for r in rows]
        life_items=[r for n,r in sorted(ranked,key=lambda pair:-pair[0]) if n][:2]
    return {
        "evidence":verified,
        "countries": countries,
        "schools": [row.name for row in schools],
        "school_items": school_items,
        "policy": policy,
        "life_items": life_items,
    }


def build_push(
    db: Session,
    student: StudentInfo | None,
    content: str,
    intent: str | None = None,
    *,
    handled_flow: bool = False,
) -> dict[str, Any] | None:
    """构造自动推送文案。无命中或当前流程已处理时返回 None。"""
    if handled_flow:
        return None
    if intent and (intent.startswith("agent_") or intent in ("human_handover", "leave_request", "feedback_submit", "referral")):
        return None
    info = lookup(db, content, student)
    if info.get("evidence"):
        result=info["evidence"]
        return {"countries":info["countries"],"schools":info["schools"],"text":result["answer"],
                "evidence":result,"sources":result["sources"]}
    if not info["countries"] and not info["school_items"]:
        return None

    lines: list[str] = []
    for school in info["school_items"][:2]:
        place = school["country"] + (f"·{school['city']}" if school.get("city") else "")
        detail = _snippet(school.get("summary") or school.get("content"))
        lines.append(f"【院校资料，来源待复核】{school['name']}（{place}）：{detail}")

    policy = info.get("policy")
    # 生活/政策类回复已给出对应内容时，不重复推政策与生活条目
    skip_country_detail = intent in ("overseas_life", "life_interest", "upselling") or (
        student is not None
        and student.abroad_country in info["countries"]
        and intent == "overseas_life"
    )
    if policy and not skip_country_detail:
        lines.append(
            f"【政策】{policy['country']}·{policy['title']}：{_snippet(policy.get('summary') or policy.get('content'))}"
        )
    life_items = info.get("life_items") or []
    if life_items and not skip_country_detail:
        for item in life_items[:1]:
            label = item.get("category_label") or "生活"
            lines.append(f"【生活·{label}】{item['title']}：{_snippet(item.get('content'))}")

    if not lines:
        return None
    text = "📚 我帮你整理了一些相关信息，供你参考，慢慢看就好～\n" + "\n".join(lines)
    return {
        "countries": info["countries"],
        "schools": info["schools"],
        "policy_id": policy["id"] if policy and not skip_country_detail else None,
        "life_ids": [i["id"] for i in life_items[:1]] if life_items and not skip_country_detail else [],
        "text": text,
    }
