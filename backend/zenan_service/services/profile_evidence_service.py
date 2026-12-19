"""M1-03 二期：画像证据账本、主体绑定、合并、评估快照与 CRM 缓存回写。

设计要点：
- profile_evidence 只追加，不物理删除；同来源同字段出现新值时，旧值置 superseded。
- 证据主值由 profile_engine.compute_field_states 统一计算，本服务只负责存取与缓存。
- 人工修改走 M3-12 写操作网关，最终以 employee_verified + is_manual_lock 证据落盘。
- M1-02 抽取在保存抽取结果的事务内自动追加证据并回写缓存，不弹确认、不调审计。
- 潜在画像合并到正式画像时，证据复制到正式主体、原证据标记 merged，保留可追溯性。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.zenan_service.db import Database
from backend.zenan_service.errors import ConflictError, NotFoundError, ValidationFailed
from backend.zenan_service.models import (
    CustomerProfile,
    PotentialCustomerProfile,
    ProfileEvalSnapshot,
    ProfileEvidence,
    ProfileRule,
)
from backend.zenan_service.services.profile_dimensions import (
    DIMENSION_CATALOG_VERSION,
    SOURCE_PRIORS,
)
from backend.zenan_service.services.profile_engine import evaluate_profile
from backend.zenan_service.services.profile_fields import (
    is_same_value,
    normalize_field,
)
from backend.zenan_service.services.profile_rule_service import serialize_rule

SUBJECT_TYPES = ("potential", "formal")

# M1-02 / 系统自动写入允许的证据来源（人工确认与规则派生的来源不在此列）
AUTO_EVIDENCE_SOURCES = {
    "agent_chat",
    "self_form",
    "official_form",
    "doc_extract",
    "import",
    "llm_infer",
}

# customer_source.source_type → 证据来源先验
_SOURCE_TYPE_TO_PRIOR = {
    "text": "agent_chat",
    "manual": "doc_extract",
    "pdf_resume": "doc_extract",
    "excel": "import",
    "import": "import",
}

_THRESHOLD_BY_TIER = {
    "high": "high_intent",
    "medium": "intervene",
    "low": "watch",
    "review": "watch",
}


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return value


def normalize_contact(value: Any) -> str:
    """联系方式归一化：手机号取 11 位数字，邮箱转小写，其余去空白转小写。"""
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    phone = normalize_field("phone", text)
    if phone is not None and phone[0]:
        return str(phone[0])
    email = normalize_field("email", text)
    if email is not None and email[0]:
        return str(email[0]).lower()
    return text.lower()


def _evidence_key(
    subject_type: str,
    subject_id: int,
    field_key: str,
    source_type: str,
    source_ref: str,
    value: Any,
) -> str:
    payload = {
        "subject_type": subject_type,
        "subject_id": int(subject_id),
        "field_key": field_key,
        "source_type": source_type,
        "source_ref": source_ref or "",
        "value": value,
    }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _base_prior(source_type: str, confidence: Any = None) -> float:
    prior = SOURCE_PRIORS.get(source_type, 0.5)
    if source_type == "doc_extract" and confidence is not None:
        try:
            factor = min(max(float(confidence), 0.0), 1.0)
        except (TypeError, ValueError):
            factor = 1.0
        prior *= factor
    return round(min(max(prior, 0.0), 0.999), 4)


def _get_subject_row(
    session: Session,
    subject_type: str,
    subject_id: int,
    *,
    for_update: bool = False,
):
    if subject_type not in SUBJECT_TYPES:
        raise ValidationFailed("subject_type 必须是 potential 或 formal")
    model = PotentialCustomerProfile if subject_type == "potential" else CustomerProfile
    stmt = select(model).where(model.id == int(subject_id))
    if for_update:
        stmt = stmt.with_for_update()
    return session.scalars(stmt).first()


def _follow_formal(session: Session, potential: PotentialCustomerProfile) -> dict[str, Any]:
    """潜在画像已联立正式画像时，把主体重定向到正式画像。"""
    if potential.formal_profile_id:
        formal = session.get(CustomerProfile, int(potential.formal_profile_id))
        if formal is not None:
            return {
                "subject_type": "formal",
                "subject_id": formal.id,
                "profile": formal,
                "created": False,
            }
    return {
        "subject_type": "potential",
        "subject_id": potential.id,
        "profile": potential,
        "created": False,
    }


def _find_potential_by_session(
    session: Session, visitor_session_id: str
) -> PotentialCustomerProfile | None:
    stmt = (
        select(PotentialCustomerProfile)
        .where(PotentialCustomerProfile.visitor_session_id == visitor_session_id)
        .order_by(PotentialCustomerProfile.id.desc())
    )
    return session.scalars(stmt).first()


def _iter_profiles(session: Session, model):
    stmt = select(model).where(model.contact_info.is_not(None)).order_by(model.id.asc())
    return session.scalars(stmt).all()


def find_potential_by_contact(
    session: Session, contact_info: str
) -> PotentialCustomerProfile | None:
    target = normalize_contact(contact_info)
    if not target:
        return None
    for row in _iter_profiles(session, PotentialCustomerProfile):
        if normalize_contact(row.contact_info) == target:
            return row
    return None


def find_formal_by_contact(
    session: Session, contact_info: str
) -> CustomerProfile | None:
    target = normalize_contact(contact_info)
    if not target:
        return None
    for row in _iter_profiles(session, CustomerProfile):
        if normalize_contact(row.contact_info) == target:
            return row
    return None


def resolve_subject(
    session: Session,
    *,
    subject_type: str | None = None,
    subject_id: int | None = None,
    visitor_session_id: str | None = None,
    contact_info: str | None = None,
    customer_name: str | None = None,
    source_channel: str | None = None,
    allow_create: bool = True,
    for_update: bool = False,
) -> dict[str, Any] | None:
    """按 1B 决策解析证据主体：显式 subject > 会话 > 联系方式 > 自动建潜在画像。

    没有任何标识时返回 None（不写证据账本）。
    """
    if subject_type or subject_id:
        if not subject_type or subject_id is None:
            raise ValidationFailed("subject_type 与 subject_id 必须成对提供")
        row = _get_subject_row(session, subject_type, int(subject_id), for_update=for_update)
        if row is None:
            raise NotFoundError(f"{subject_type} 画像不存在：id={subject_id}")
        if subject_type == "potential":
            return _follow_formal(session, row)
        return {"subject_type": "formal", "subject_id": row.id, "profile": row, "created": False}

    session_id = (visitor_session_id or "").strip() or None
    if session_id:
        pot = _find_potential_by_session(session, session_id)
        if pot is not None:
            return _follow_formal(session, pot)

    contact = normalize_contact(contact_info)
    if contact:
        pot = find_potential_by_contact(session, contact)
        if pot is not None:
            return _follow_formal(session, pot)
        formal = find_formal_by_contact(session, contact)
        if formal is not None:
            return {
                "subject_type": "formal",
                "subject_id": formal.id,
                "profile": formal,
                "created": False,
            }

    if not allow_create or not (session_id or contact):
        return None

    name = None
    if customer_name:
        normalized = normalize_field("name", customer_name)
        if normalized is not None:
            name = normalized[0]
    pot = PotentialCustomerProfile(
        visitor_session_id=session_id,
        customer_name=name,
        contact_info=contact or None,
        source_channel=source_channel or "customer_agent",
        threshold_level="unreached",
        has_competitor_flag=0,
    )
    session.add(pot)
    session.flush()
    return {"subject_type": "potential", "subject_id": pot.id, "profile": pot, "created": True}


# ---------------------------------------------------------------------------
# 证据写入
# ---------------------------------------------------------------------------
def _add_evidence_row(
    session: Session,
    *,
    subject_type: str,
    subject_id: int,
    field_key: str,
    value: Any,
    raw_value: Any = None,
    source_type: str,
    source_ref: str | None = None,
    operator_id: int | None = None,
    observed_at: datetime | None = None,
    prior: float | None = None,
    is_override: bool = False,
    is_manual_lock: bool = False,
    unlock_previous_manual: bool = False,
) -> ProfileEvidence | None:
    """写入一条证据（幂等：同 key 已存在则跳过；同来源同字段旧值置 superseded）。"""
    normalized = normalize_field(field_key, value)
    if normalized is None:
        return None
    normalized_value = normalized[0]
    observed = observed_at or _now()
    ref = source_ref or ""
    key = _evidence_key(
        subject_type, subject_id, field_key, source_type, ref, normalized_value
    )

    existing = session.scalars(
        select(ProfileEvidence).where(ProfileEvidence.evidence_key == key)
    ).first()
    if existing is not None:
        if existing.status == "superseded":
            # 同值证据重新出现（例如来源再次抽取到同一值），恢复为 active
            existing.status = "active"
            existing.observed_at = observed
            existing.raw_value = str(raw_value)[:1000] if raw_value is not None else existing.raw_value
            existing.base_prior = prior if prior is not None else existing.base_prior
        return existing

    if unlock_previous_manual:
        old_rows = session.scalars(
            select(ProfileEvidence).where(
                ProfileEvidence.subject_type == subject_type,
                ProfileEvidence.subject_id == int(subject_id),
                ProfileEvidence.field_key == field_key,
                ProfileEvidence.status == "active",
                ProfileEvidence.source_type == "employee_verified",
            )
        ).all()
        for row in old_rows:
            row.is_manual_lock = False
            row.status = "superseded"
    elif ref:
        # 同来源同字段出现新值：旧值保留但不再参与主值计算
        old_rows = session.scalars(
            select(ProfileEvidence).where(
                ProfileEvidence.subject_type == subject_type,
                ProfileEvidence.subject_id == int(subject_id),
                ProfileEvidence.field_key == field_key,
                ProfileEvidence.source_type == source_type,
                ProfileEvidence.source_ref == ref,
                ProfileEvidence.status == "active",
            )
        ).all()
        for row in old_rows:
            if row.evidence_key != key:
                row.status = "superseded"
                row.is_manual_lock = False

    row = ProfileEvidence(
        subject_type=subject_type,
        subject_id=int(subject_id),
        field_key=field_key,
        value_json=normalized_value,
        raw_value=str(raw_value)[:1000] if raw_value is not None else None,
        source_type=source_type,
        source_ref=ref or None,
        operator_id=operator_id,
        observed_at=observed,
        base_prior=prior if prior is not None else None,
        is_override=bool(is_override),
        is_manual_lock=bool(is_manual_lock),
        evidence_key=key,
        status="active",
    )
    session.add(row)
    session.flush()
    return row


def _append_extraction_fields(
    session: Session,
    subject_type: str,
    subject_id: int,
    fields: dict[str, Any],
    *,
    source_type: str,
    source_ref: str,
    operator_id: int | None = None,
) -> int:
    written = 0
    now = _now()
    for field_key, raw in (fields or {}).items():
        if not field_key:
            continue
        if isinstance(raw, dict):
            status = raw.get("status")
            value = raw.get("value")
            confidence = raw.get("confidence")
            raw_value = raw.get("raw_value")
        else:
            status = None
            value = raw
            confidence = None
            raw_value = raw
        if status == "missing" or value in (None, "", [], {}):
            continue
        row = _add_evidence_row(
            session,
            subject_type=subject_type,
            subject_id=subject_id,
            field_key=str(field_key),
            value=value,
            raw_value=raw_value if raw_value is not None else value,
            source_type=source_type,
            source_ref=source_ref,
            operator_id=operator_id,
            observed_at=now,
            prior=_base_prior(source_type, confidence),
        )
        if row is not None:
            written += 1
    return written


def append_manual_field_evidence(
    session: Session,
    *,
    subject_type: str,
    subject_id: int,
    field_key: str,
    value: Any,
    operator_id: int,
    request_id: str | None = None,
) -> ProfileEvidence | None:
    """员工人工修改字段：写 employee_verified 证据并加锁，旧人工证据解除锁定。"""
    ref = f"write:{request_id}" if request_id else None
    return _add_evidence_row(
        session,
        subject_type=subject_type,
        subject_id=subject_id,
        field_key=field_key,
        value=value,
        raw_value=value,
        source_type="employee_verified",
        source_ref=ref,
        operator_id=operator_id,
        observed_at=_now(),
        prior=SOURCE_PRIORS["employee_verified"],
        is_override=True,
        is_manual_lock=True,
        unlock_previous_manual=True,
        # 同一写操作同一字段共用 ref，新值新 key 时旧值由 unlock_previous_manual 处理
        # 这里仍需让同 ref 旧值失效：在下面手动处理
    )


def _extraction_value(fields: dict[str, Any], field_key: str) -> Any:
    raw = (fields or {}).get(field_key)
    if isinstance(raw, dict):
        return raw.get("value")
    return raw


def _source_meta(source_row) -> dict[str, Any]:
    parse_result = getattr(source_row, "parse_result", None) or {}
    if not isinstance(parse_result, dict):
        return {}
    meta = parse_result.get("meta") or {}
    return meta if isinstance(meta, dict) else {}


def evidence_source_for_source(source_row, meta: dict[str, Any]) -> str:
    explicit = str(meta.get("source_prior") or "").strip()
    if explicit in AUTO_EVIDENCE_SOURCES:
        return explicit
    source_type = getattr(source_row, "source_type", "") or ""
    if meta.get("input_mode") == "voice":
        return "agent_chat"
    return _SOURCE_TYPE_TO_PRIOR.get(source_type, "agent_chat")


def append_evidence_from_source(
    session: Session,
    source_row,
    extraction: dict[str, Any],
    *,
    operator_id: int | None = None,
) -> dict[str, Any]:
    """M1-02 抽取保存后的自动追加：解析主体 → 追加证据 → 同事务回写缓存。"""
    meta = _source_meta(source_row)
    fields = (extraction or {}).get("fields") or {}
    if not fields:
        return {"written": 0, "subject": None, "reason": "no_extracted_fields"}

    phone_value = _extraction_value(fields, "phone")
    email_value = _extraction_value(fields, "email")
    contact_info = meta.get("contact_info") or phone_value or email_value
    name_value = _extraction_value(fields, "name")
    customer_name = meta.get("customer_name") or name_value

    subject = resolve_subject(
        session,
        subject_type=meta.get("subject_type"),
        subject_id=meta.get("subject_id"),
        visitor_session_id=meta.get("visitor_session_id"),
        contact_info=contact_info,
        customer_name=customer_name,
        source_channel=meta.get("source_channel"),
        allow_create=True,
    )
    if subject is None:
        return {"written": 0, "subject": None, "reason": "no_subject_identifier"}

    source_type = evidence_source_for_source(source_row, meta)
    source_ref = f"source:{source_row.id}"
    written = _append_extraction_fields(
        session,
        subject["subject_type"],
        subject["subject_id"],
        fields,
        source_type=source_type,
        source_ref=source_ref,
        operator_id=operator_id,
    )
    cache = evaluate_and_write_cache(
        session, subject["subject_type"], subject["subject_id"]
    )
    return {
        "written": written,
        "subject_type": subject["subject_type"],
        "subject_id": subject["subject_id"],
        "created": subject["created"],
        "source_prior": source_type,
        "source_ref": source_ref,
        "cache": cache,
    }


# ---------------------------------------------------------------------------
# 主体状态读取与评估
# ---------------------------------------------------------------------------
def _enabled_rules(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ProfileRule)
        .where(ProfileRule.status == 1)
        .order_by(ProfileRule.priority.desc(), ProfileRule.id.asc())
    ).all()
    return [serialize_rule(row) for row in rows]


def _load_subject_state(
    session: Session, subject_type: str, subject_id: int
) -> dict[str, Any]:
    row = _get_subject_row(session, subject_type, subject_id)
    if row is None:
        raise NotFoundError(f"{subject_type} 画像不存在：id={subject_id}")

    evidence_rows = session.scalars(
        select(ProfileEvidence)
        .where(
            ProfileEvidence.subject_type == subject_type,
            ProfileEvidence.subject_id == int(subject_id),
            ProfileEvidence.status == "active",
        )
        .order_by(ProfileEvidence.id.asc())
    ).all()

    fields: dict[str, Any] = {}
    if subject_type == "formal" and isinstance(row.background_info, dict):
        background = row.background_info
        if isinstance(background.get("fields"), dict):
            background = background["fields"]
        for key, value in background.items():
            if isinstance(value, dict) and "value" in value:
                value = value.get("value")
            fields[key] = value

    evidence = [
        {
            "id": item.id,
            "field_key": item.field_key,
            "value": item.value_json,
            "raw_value": item.raw_value,
            "source_type": item.source_type,
            "source_ref": item.source_ref,
            "base_prior": item.base_prior,
            "observed_at": item.observed_at,
            "operator_id": item.operator_id,
            "is_override": bool(item.is_override),
            "is_manual_lock": bool(item.is_manual_lock),
        }
        for item in evidence_rows
    ]
    return {
        "row": row,
        "subject_type": subject_type,
        "subject_id": int(subject_id),
        "fields": fields,
        "evidence": evidence,
        "default_source_type": "official_form" if subject_type == "formal" else "agent_chat",
    }


def evaluate_subject_in_session(
    session: Session,
    subject_type: str,
    subject_id: int,
    *,
    stage: str | None = None,
    product_lines: list[str] | None = None,
    llm_dimensions: dict[str, Any] | None = None,
    extra_fields: dict[str, Any] | None = None,
    extra_evidence: list[Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    state = _load_subject_state(session, subject_type, subject_id)
    fields = dict(state["fields"])
    if extra_fields:
        fields.update(extra_fields)
    evidence = list(state["evidence"])
    if extra_evidence:
        evidence.extend(extra_evidence)
    rules = _enabled_rules(session)
    actual_stage = stage or ("formal" if subject_type == "formal" else "potential")
    evaluation = evaluate_profile(
        fields=fields,
        evidence=evidence,
        llm_dimensions=llm_dimensions,
        source_type=state["default_source_type"],
        stage=actual_stage,
        rules=rules,
        product_lines=product_lines,
        now=now,
    )
    return {
        "evaluation": evaluation,
        "state": state,
        "rules": rules,
        "inputs": {
            "stage": actual_stage,
            "fields": fields,
            "evidence": evidence,
            "rules": [
                {
                    "id": rule.get("id"),
                    "product_line": rule.get("product_line"),
                    "version": (rule.get("rule_content") or {}).get("rule_version"),
                }
                for rule in rules
            ],
            "product_lines": product_lines,
            "llm_dimensions": llm_dimensions,
        },
    }


def _main_product(products: list[dict[str, Any]]) -> dict[str, Any] | None:
    """主产品：matched 中 fit_score 最高；否则 matched 第一条；否则第一条。"""
    if not products:
        return None
    matched = [p for p in products if p.get("eligibility") == "matched"]
    scored = [p for p in matched if p.get("fit_score") is not None]
    if scored:
        return max(scored, key=lambda p: (float(p["fit_score"]), str(p.get("product_line") or "")))
    if matched:
        return matched[0]
    return products[0]


def _cache_summary_from_evaluation(evaluation: dict[str, Any]) -> dict[str, Any]:
    products = evaluation.get("products") or []
    main = _main_product(products)
    matched = any(p.get("eligibility") == "matched" for p in products)

    dimension_scores: dict[str, Any] = {}
    for dim in evaluation.get("dimensions") or []:
        key = dim.get("key")
        score = dim.get("score")
        dimension_scores[key] = (
            round(float(score) * 100.0, 2) if score is not None else None
        )

    if matched:
        match_result = "matched"
    elif any(p.get("eligibility") == "needs_info" for p in products):
        match_result = "partial"
    elif any(p.get("eligibility") == "not_matched" for p in products):
        match_result = "not_matched"
    else:
        match_result = None

    match_score = None
    if main is not None and main.get("eligibility") == "matched" and main.get("fit_score") is not None:
        match_score = round(float(main["fit_score"]), 2)
    fit_confidence = None
    if main is not None and main.get("fit_confidence") is not None:
        fit_confidence = float(main["fit_confidence"])

    tier = (main or {}).get("tier")
    threshold_level = _THRESHOLD_BY_TIER.get(tier or "", "unreached")
    if match_result != "matched":
        threshold_level = "unreached"

    recommended_programs: list[dict[str, Any]] = []
    if main is not None:
        for track in main.get("tracks") or []:
            if track.get("status") == "matched":
                recommended_programs.append(
                    {
                        "track_id": track.get("id"),
                        "track_name": track.get("name"),
                        "sub_projects": track.get("sub_projects") or [],
                    }
                )

    return {
        "main": main,
        "match_result": match_result,
        "match_score": match_score,
        "fit_confidence": fit_confidence,
        "threshold_level": threshold_level,
        "dimension_scores": dimension_scores,
        "recommended_programs": recommended_programs,
    }


def _write_cache_from_evaluation(
    session: Session,
    subject_type: str,
    subject_id: int,
    evaluation: dict[str, Any],
    *,
    operator_id: int | None = None,
    mark_reviewed: bool = False,
) -> dict[str, Any]:
    summary = _cache_summary_from_evaluation(evaluation)
    main = summary["main"]
    row = _get_subject_row(session, subject_type, subject_id)
    if row is None:
        raise NotFoundError(f"{subject_type} 画像不存在：id={subject_id}")

    field_values = {
        key: state.get("value")
        for key, state in (evaluation.get("fields") or {}).items()
        if isinstance(state, dict) and state.get("value") is not None
    }

    if subject_type == "formal":
        row.background_info = field_values
        row.match_result = summary["match_result"]
        row.matched_product = (
            main.get("product_line")
            if main is not None and main.get("eligibility") == "matched"
            else None
        )
        row.match_score = summary["match_score"]
        if main is not None:
            reasons = [str(reason) for reason in (main.get("reasons") or []) if reason]
            row.match_reason = "；".join(reasons)[:2000] if reasons else None
        else:
            row.match_reason = None
        row.recommended_programs = summary["recommended_programs"]
        row.rule_id = main.get("rule_id") if main is not None else None
        row.confidence_score = (
            round(summary["fit_confidence"] * 100.0, 2)
            if summary["fit_confidence"] is not None
            else None
        )
        if not row.customer_name and field_values.get("name"):
            row.customer_name = str(field_values["name"])[:64]
        if not row.contact_info:
            contact = field_values.get("phone") or field_values.get("email")
            if contact:
                row.contact_info = normalize_contact(contact)[:128] or None
        if mark_reviewed:
            row.is_reviewed = 1
            if operator_id is not None:
                row.evaluator_id = int(operator_id)
    else:
        row.dimension_scores = summary["dimension_scores"]
        row.composite_score = summary["match_score"]
        row.threshold_level = summary["threshold_level"]
        if not row.customer_name and field_values.get("name"):
            row.customer_name = str(field_values["name"])[:64]
        if not row.contact_info:
            contact = field_values.get("phone") or field_values.get("email")
            if contact:
                row.contact_info = normalize_contact(contact)[:128] or None

    session.flush()
    return {
        "subject_type": subject_type,
        "subject_id": int(subject_id),
        "matched_product": getattr(row, "matched_product", None)
        if subject_type == "formal"
        else (main.get("product_line") if main else None),
        "match_result": summary["match_result"],
        "match_score": summary["match_score"],
        "threshold_level": summary["threshold_level"],
        "composite_score": summary["match_score"],
        "fit_confidence": summary["fit_confidence"],
    }


def evaluate_and_write_cache(
    session: Session,
    subject_type: str,
    subject_id: int,
    *,
    operator_id: int | None = None,
    mark_reviewed: bool = False,
    stage: str | None = None,
    product_lines: list[str] | None = None,
    llm_dimensions: dict[str, Any] | None = None,
    extra_fields: dict[str, Any] | None = None,
    extra_evidence: list[Any] | None = None,
) -> dict[str, Any]:
    result = evaluate_subject_in_session(
        session,
        subject_type,
        subject_id,
        stage=stage,
        product_lines=product_lines,
        llm_dimensions=llm_dimensions,
        extra_fields=extra_fields,
        extra_evidence=extra_evidence,
    )
    cache = _write_cache_from_evaluation(
        session,
        subject_type,
        subject_id,
        result["evaluation"],
        operator_id=operator_id,
        mark_reviewed=mark_reviewed,
    )
    return cache


# ---------------------------------------------------------------------------
# 快照
# ---------------------------------------------------------------------------
def _input_hash(inputs: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(inputs).encode("utf-8")).hexdigest()


def write_snapshot(
    session: Session,
    subject_type: str,
    subject_id: int,
    evaluation: dict[str, Any],
    *,
    inputs: dict[str, Any] | None = None,
) -> int:
    products = evaluation.get("products") or []
    main = _main_product(products)
    raw_inputs = inputs if inputs is not None else evaluation
    # 落库前做一次 JSON 归一化（datetime 等转字符串），保证 input_json 可写入 MySQL JSON 列
    safe_inputs = json.loads(_canonical(raw_inputs))
    row = ProfileEvalSnapshot(
        subject_type=subject_type,
        subject_id=int(subject_id),
        product_line=(main or {}).get("product_line") or "",
        rule_id=(main or {}).get("rule_id"),
        rule_version=(main or {}).get("rule_version"),
        catalog_version=evaluation.get("catalog_version") or DIMENSION_CATALOG_VERSION,
        input_hash=_input_hash(raw_inputs),
        input_json=safe_inputs,
        result_json=evaluation,
    )
    session.add(row)
    session.flush()
    return int(row.id)


# ---------------------------------------------------------------------------
# 合并
# ---------------------------------------------------------------------------
def merge_candidates(session: Session, potential: PotentialCustomerProfile) -> list[dict[str, Any]]:
    """按规范化联系方式返回正式画像候选（只读）。"""
    target = normalize_contact(potential.contact_info)
    if not target:
        return []
    out = []
    for row in _iter_profiles(session, CustomerProfile):
        if normalize_contact(row.contact_info) == target:
            out.append(
                {
                    "formal_profile_id": row.id,
                    "customer_name": row.customer_name,
                    "contact_info": row.contact_info,
                    "matched_product": row.matched_product,
                    "match_result": row.match_result,
                }
            )
    return out


def merge_potential_to_formal(
    session: Session,
    potential: PotentialCustomerProfile,
    formal: CustomerProfile,
) -> dict[str, Any]:
    """把潜在画像证据归并到正式画像并回填 formal_profile_id（幂等）。"""
    if potential.formal_profile_id:
        if int(potential.formal_profile_id) != int(formal.id):
            raise ConflictError(
                f"潜在画像 {potential.id} 已合并到正式画像 {potential.formal_profile_id}，不能再合并到 {formal.id}"
            )
        cache = evaluate_and_write_cache(session, "formal", formal.id)
        return {
            "potential_id": potential.id,
            "formal_id": formal.id,
            "merged_evidence": 0,
            "already_merged": True,
            "cache": cache,
        }

    rows = session.scalars(
        select(ProfileEvidence)
        .where(
            ProfileEvidence.subject_type == "potential",
            ProfileEvidence.subject_id == int(potential.id),
            ProfileEvidence.status == "active",
        )
        .order_by(ProfileEvidence.id.asc())
    ).all()

    copied = 0
    for row in rows:
        key = _evidence_key(
            "formal",
            formal.id,
            row.field_key,
            row.source_type,
            row.source_ref or "",
            row.value_json,
        )
        exists = session.scalars(
            select(ProfileEvidence).where(ProfileEvidence.evidence_key == key)
        ).first()
        if exists is None:
            session.add(
                ProfileEvidence(
                    subject_type="formal",
                    subject_id=int(formal.id),
                    field_key=row.field_key,
                    value_json=row.value_json,
                    raw_value=row.raw_value,
                    source_type=row.source_type,
                    source_ref=row.source_ref,
                    operator_id=row.operator_id,
                    observed_at=row.observed_at,
                    base_prior=row.base_prior,
                    is_override=bool(row.is_override),
                    is_manual_lock=bool(row.is_manual_lock),
                    evidence_key=key,
                    status="active",
                )
            )
            copied += 1
        row.status = "merged"

    potential.formal_profile_id = formal.id
    if not formal.customer_name and potential.customer_name:
        formal.customer_name = potential.customer_name
    if not formal.contact_info and potential.contact_info:
        formal.contact_info = potential.contact_info
    session.flush()
    cache = evaluate_and_write_cache(session, "formal", formal.id)
    return {
        "potential_id": potential.id,
        "formal_id": formal.id,
        "merged_evidence": copied,
        "already_merged": False,
        "cache": cache,
    }


# ---------------------------------------------------------------------------
# 对外服务（供路由 / 脚本使用，自己管理会话）
# ---------------------------------------------------------------------------
class ProfileEvidenceService:
    def __init__(self, db: Database):
        self.db = db

    def evaluate_subject(
        self,
        subject_type: str,
        subject_id: int,
        *,
        stage: str | None = None,
        product_lines: list[str] | None = None,
        llm_dimensions: dict[str, Any] | None = None,
        extra_fields: dict[str, Any] | None = None,
        extra_evidence: list[Any] | None = None,
        record_snapshot: bool = True,
    ) -> dict[str, Any]:
        session = self.db.session()
        try:
            result = evaluate_subject_in_session(
                session,
                subject_type,
                subject_id,
                stage=stage,
                product_lines=product_lines,
                llm_dimensions=llm_dimensions,
                extra_fields=extra_fields,
                extra_evidence=extra_evidence,
            )
            data = dict(result["evaluation"])
            state = result["state"]
            data["subject"] = {
                "subject_type": state["subject_type"],
                "subject_id": state["subject_id"],
                "evidence_count": len(state["evidence"]),
            }
            if record_snapshot:
                snapshot_id = write_snapshot(
                    session,
                    subject_type,
                    subject_id,
                    result["evaluation"],
                    inputs=result["inputs"],
                )
                data["snapshot_id"] = snapshot_id
            session.commit()
            return data
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def list_evidence(
        self,
        subject_type: str,
        subject_id: int,
        *,
        include_inactive: bool = False,
    ) -> dict[str, Any]:
        session = self.db.session()
        try:
            if _get_subject_row(session, subject_type, subject_id) is None:
                raise NotFoundError(f"{subject_type} 画像不存在：id={subject_id}")
            stmt = select(ProfileEvidence).where(
                ProfileEvidence.subject_type == subject_type,
                ProfileEvidence.subject_id == int(subject_id),
            )
            if not include_inactive:
                stmt = stmt.where(ProfileEvidence.status == "active")
            rows = session.scalars(stmt.order_by(ProfileEvidence.id.asc())).all()
            items = [
                {
                    "id": row.id,
                    "subject_type": row.subject_type,
                    "subject_id": row.subject_id,
                    "field_key": row.field_key,
                    "value": row.value_json,
                    "raw_value": row.raw_value,
                    "source_type": row.source_type,
                    "source_ref": row.source_ref,
                    "operator_id": row.operator_id,
                    "observed_at": _iso(row.observed_at),
                    "base_prior": row.base_prior,
                    "is_override": bool(row.is_override),
                    "is_manual_lock": bool(row.is_manual_lock),
                    "status": row.status,
                    "create_time": _iso(row.create_time),
                }
                for row in rows
            ]
            return {"total": len(items), "items": items}
        finally:
            session.close()

    def list_snapshots(
        self,
        subject_type: str,
        subject_id: int,
        *,
        limit: int = 20,
    ) -> dict[str, Any]:
        session = self.db.session()
        try:
            if _get_subject_row(session, subject_type, subject_id) is None:
                raise NotFoundError(f"{subject_type} 画像不存在：id={subject_id}")
            rows = session.scalars(
                select(ProfileEvalSnapshot)
                .where(
                    ProfileEvalSnapshot.subject_type == subject_type,
                    ProfileEvalSnapshot.subject_id == int(subject_id),
                )
                .order_by(ProfileEvalSnapshot.id.desc())
                .limit(max(1, min(int(limit), 100)))
            ).all()
            items = [
                {
                    "id": row.id,
                    "subject_type": row.subject_type,
                    "subject_id": row.subject_id,
                    "product_line": row.product_line,
                    "rule_id": row.rule_id,
                    "rule_version": row.rule_version,
                    "catalog_version": row.catalog_version,
                    "input_hash": row.input_hash,
                    "result": row.result_json,
                    "create_time": _iso(row.create_time),
                }
                for row in rows
            ]
            return {"total": len(items), "items": items}
        finally:
            session.close()

    def merge_candidates(self, *, potential_id: int) -> dict[str, Any]:
        session = self.db.session()
        try:
            potential = session.get(PotentialCustomerProfile, int(potential_id))
            if potential is None:
                raise NotFoundError(f"potential 画像不存在：id={potential_id}")
            candidates = merge_candidates(session, potential)
            return {
                "potential_id": potential.id,
                "contact_info": potential.contact_info,
                "formal_profile_id": potential.formal_profile_id,
                "total": len(candidates),
                "candidates": candidates,
            }
        finally:
            session.close()
