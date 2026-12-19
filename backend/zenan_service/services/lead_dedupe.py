"""M1-07 客户查重工具（纯函数 + DB 查询）。

口径（用户既定）：**姓名 + 手机号双重认证**。
- 姓名与手机号都归一化后相等 → exact（确定重复，建议合并）；
- 只命中其中一项 → suspected（疑似重复，提示顾问人工确认合并或新建）；
- 都不命中 → 不返回该候选。

不写库，纯查询；合并动作走 M3-12 写操作网关（crm.lead.merge）。
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.zenan_service.models import CrmLead
from backend.zenan_service.services.masking import mask_string
from backend.zenan_service.services.profile_fields import normalize_phone

SCORE_NAME = 50
SCORE_PHONE = 50
MATCH_EXACT = "exact"
MATCH_SUSPECTED = "suspected"
MATCH_NONE = "none"

_NAME_STRIP_RE = re.compile(r"[\s\u3000·•.,，。\-_()（）/\\]")
_PHONE_SPLIT_RE = re.compile(r"[/,，;；\s]+")
_NAME_SQL_STRIP_CHARS = (" ", "\u3000", "·", "•", ".", ",", "，", "。", "-", "_", "(", ")", "（", "）", "/", "\\")
_PHONE_SQL_STRIP_CHARS = (" ", "-", "(", ")", "（", "）")


def _name_expr():
    """SQL 侧姓名粗筛表达式：与 normalize_name 保持同一套分隔符剔除 + 小写。"""
    expr = func.lower(CrmLead.customer_name)
    for char in _NAME_SQL_STRIP_CHARS:
        expr = func.replace(expr, char, "")
    return expr


def _phone_expr():
    """SQL 侧联系方式粗筛表达式：去掉常见分隔符与 +86 前缀，便于 LIKE 命中。"""
    expr = CrmLead.contact_info
    for char in _PHONE_SQL_STRIP_CHARS:
        expr = func.replace(expr, char, "")
    return func.replace(expr, "+86", "")


def normalize_name(value: Any) -> str | None:
    """姓名归一化：去空白与常见分隔符、英文转小写；空值返回 None。"""
    if value is None:
        return None
    text = _NAME_STRIP_RE.sub("", str(value))
    text = text.strip().lower()
    return text or None


def extract_phone(value: Any) -> str | None:
    """从联系方式中提取归一化手机号（支持 `138.../邮箱`、`+86 138...` 等写法）。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    direct = normalize_phone(text)
    if direct:
        return direct
    for part in _PHONE_SPLIT_RE.split(text):
        phone = normalize_phone(part)
        if phone:
            return phone
    return None


def match_lead(lead: CrmLead, name: str | None, phone: str | None) -> dict[str, Any] | None:
    """判断一条线索与查询条件是否重复；不命中返回 None。"""
    lead_name = normalize_name(lead.customer_name)
    lead_phone = extract_phone(lead.contact_info)
    matched_by: list[str] = []
    score = 0
    if name and lead_name and name == lead_name:
        matched_by.append("name")
        score += SCORE_NAME
    if phone and lead_phone and phone == lead_phone:
        matched_by.append("phone")
        score += SCORE_PHONE
    if not matched_by:
        return None
    if len(matched_by) == 2:
        level = MATCH_EXACT
    else:
        level = MATCH_SUSPECTED
    return {
        "lead_id": int(lead.id),
        "customer_name": lead.customer_name,
        "contact_info_masked": mask_string(lead.contact_info or ""),
        "status": lead.status,
        "owner_employee_id": int(lead.owner_employee_id) if lead.owner_employee_id else None,
        "source_channel": lead.source_channel,
        "match_level": level,
        "matched_by": matched_by,
        "score": score,
        "create_time": lead.create_time.isoformat(timespec="seconds") if lead.create_time else None,
    }


def find_duplicates(
    session: Session,
    customer_name: Any,
    contact_info: Any,
    *,
    exclude_lead_id: int | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """按姓名+手机号查重，返回候选列表（按得分降序、ID 升序）。"""
    name = normalize_name(customer_name)
    phone = extract_phone(contact_info)
    result: dict[str, Any] = {
        "input": {"customer_name": customer_name, "phone": phone},
        "is_duplicate": False,
        "match_level": MATCH_NONE,
        "suggested_action": "create_new",
        "matched_by": [],
        "candidates": [],
    }
    if not name and not phone:
        return result

    stmt = select(CrmLead).where(CrmLead.is_merged == 0)
    if exclude_lead_id is not None:
        stmt = stmt.where(CrmLead.id != int(exclude_lead_id))
    conditions = []
    if phone:
        conditions.append(_phone_expr().like(f"%{phone}%"))
    if name:
        # SQL 粗筛与 normalize_name 同口径（去分隔符+小写），避免大小写/分隔符不同的姓名漏查
        conditions.append(_name_expr() == name)
    if conditions:
        stmt = stmt.where(or_(*conditions))
    leads = session.execute(stmt.order_by(CrmLead.id.asc())).scalars().all()

    candidates: list[dict[str, Any]] = []
    for lead in leads:
        candidate = match_lead(lead, name, phone)
        if candidate is not None:
            candidates.append(candidate)
    candidates.sort(key=lambda item: (-item["score"], item["lead_id"]))
    candidates = candidates[: max(1, int(limit))]

    exact = [c for c in candidates if c["match_level"] == MATCH_EXACT]
    suspected = [c for c in candidates if c["match_level"] == MATCH_SUSPECTED]
    result["candidates"] = candidates
    if exact:
        result["is_duplicate"] = True
        result["match_level"] = MATCH_EXACT
        result["matched_by"] = exact[0]["matched_by"]
        result["suggested_action"] = "confirm_merge"
    elif suspected:
        result["is_duplicate"] = False
        result["match_level"] = MATCH_SUSPECTED
        result["matched_by"] = suspected[0]["matched_by"]
        result["suggested_action"] = "review_then_merge_or_create"
    return result


def find_duplicates_for_lead(session: Session, lead_id: int, *, limit: int = 20) -> dict[str, Any]:
    """对已存在的线索查重（排除自己）。"""
    lead = session.execute(select(CrmLead).where(CrmLead.id == int(lead_id))).scalars().first()
    if lead is None:
        return {
            "input": {"lead_id": int(lead_id)},
            "is_duplicate": False,
            "match_level": MATCH_NONE,
            "suggested_action": "create_new",
            "matched_by": [],
            "candidates": [],
        }
    result = find_duplicates(
        session,
        lead.customer_name,
        lead.contact_info,
        exclude_lead_id=int(lead.id),
        limit=limit,
    )
    result["input"]["lead_id"] = int(lead.id)
    return result
