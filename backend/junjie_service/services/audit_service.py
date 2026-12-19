"""M0-04 independent audit: fail closed, persist every outcome, never log secrets."""

from __future__ import annotations

import hmac
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterator
from uuid import uuid4

import httpx

from common import CODE_AUDIT_REJECTED, CODE_INTERNAL
from config import Settings
from db import db_cursor
from schemas.audit import AuditCheckRequest

logger = logging.getLogger("junjie.audit")

_SENSITIVE_KEY = re.compile(
    r"(?:password|passwd|pwd|secret|token|api[_-]?key|authorization|credential|"
    r"id[_-]?card|identity[_-]?no|bank[_-]?card|cookie|session)",
    re.IGNORECASE,
)
_PHONE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_ID_CARD = re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)")
_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_KEYISH = re.compile(r"\b(?:app|sk|key)-[A-Za-z0-9_-]{8,}\b")


def mask_text(value: str) -> str:
    """Mask common personal/credential data in free text and rule reasons."""
    value = _BEARER.sub("Bearer [REDACTED]", value)
    value = _KEYISH.sub("[REDACTED]", value)
    value = _ID_CARD.sub(r"\1********\2", value)
    value = _PHONE.sub(r"\1****\2", value)
    return _EMAIL.sub(r"\1***@\2", value)


def mask_payload(value: Any) -> Any:
    if isinstance(value, dict):
        masked: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if _SENSITIVE_KEY.search(key_text):
                masked[key_text] = "[REDACTED]"
            elif key_text.lower() in {"phone", "mobile", "tel", "email", "id_card"}:
                masked[key_text] = mask_text(str(item)) if item is not None else None
            else:
                masked[key_text] = mask_payload(item)
        return masked
    if isinstance(value, list):
        return [mask_payload(item) for item in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


class AuditError(Exception):
    def __init__(self, code: int, message: str, data: dict[str, Any] | None, http_status: int):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.http_status = http_status


@dataclass(frozen=True)
class AuditDecision:
    status: str
    reason: str
    audit_model: str | None = None
    risk_level: str | None = None
    workflow_run_id: str | None = None
    violated_rules: tuple[str, ...] = ()
    available: bool = True


def verify_service_token(settings: Settings, presented: str | None) -> None:
    expected = settings.audit_service_token.strip()
    if not expected:
        raise AuditError(CODE_INTERNAL, "审计服务未配置调用凭证", None, 503)
    if not presented or not hmac.compare_digest(presented, expected):
        raise AuditError(CODE_AUDIT_REJECTED, "审计服务调用凭证无效", None, 403)


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _extract_json_object(text: Any) -> dict[str, Any] | None:
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def build_inputs(settings: Settings, request: AuditCheckRequest) -> tuple[dict[str, str], dict[str, Any]]:
    masked_payload = mask_payload(request.payload)
    request_id = request.request_id or f"junjie-audit-{uuid4().hex}"
    context_text = mask_text(request.context_text) if request.context_text else ""
    inputs = {
        "module_name": request.module_name,
        "action_type": request.action_type,
        "audit_model": settings.audit_dify_model.strip(),
        "primary_model": request.primary_model,
        "payload_json": _json_text(masked_payload),
        "operator_id": str(request.operator_id),
        "target_table": request.target_table,
        "target_id": str(request.target_id) if request.target_id is not None else "",
        "keywords": ",".join(request.keywords),
        "context_text": context_text,
        "rule_version": request.rule_version,
        "confidence_threshold": f"{request.confidence_threshold:.2f}",
        "request_id": request_id,
    }
    return inputs, masked_payload


def call_audit_workflow(settings: Settings, inputs: dict[str, str]) -> dict[str, Any]:
    """Call the published Dify workflow in blocking mode. No automatic retry."""
    url = settings.audit_dify_url
    if not url or not settings.audit_dify_api_key.strip():
        raise RuntimeError("audit workflow not configured")
    headers = {"Authorization": f"Bearer {settings.audit_dify_api_key}", "Content-Type": "application/json"}
    body = {"inputs": inputs, "response_mode": "blocking", "user": "junjie-m0-04-service"}
    with httpx.Client(
        timeout=settings.audit_dify_timeout_seconds,
        verify=not settings.audit_dify_insecure_tls,
        follow_redirects=False,
    ) as client:
        response = client.post(url, headers=headers, json=body)
        response.raise_for_status()
        parsed = response.json()
    if not isinstance(parsed, dict):
        raise ValueError("audit workflow response is not an object")
    return parsed


def interpret_workflow(
    outer: Any,
    settings: Settings,
    request: AuditCheckRequest,
) -> AuditDecision:
    """Reject malformed/unavailable/contradictory Dify outputs rather than trusting them."""
    def unavailable(reason: str = "独立审计结果不可用，未放行") -> AuditDecision:
        return AuditDecision(status="pending", reason=reason, available=False)

    if not isinstance(outer, dict):
        return unavailable()
    data = outer.get("data")
    if not isinstance(data, dict):
        return unavailable()
    run_id = outer.get("workflow_run_id") or data.get("id")
    run_id = str(run_id)[:128] if run_id is not None else None
    if str(data.get("status", "")).lower() != "succeeded":
        return unavailable()
    outputs = data.get("outputs")
    if not isinstance(outputs, dict):
        return unavailable()
    expected_model = settings.audit_dify_model.strip()
    audit_model = outputs.get("audit_model")
    outer_status = str(outputs.get("audit_status", "")).strip().lower()
    if not isinstance(audit_model, str) or not audit_model.strip() or outer_status not in {"approved", "rejected", "pending"}:
        return unavailable()
    audit_model = audit_model.strip()
    inner = _extract_json_object(outputs.get("audit_result"))
    if inner is None:
        return unavailable()
    inner_status = str(inner.get("audit_status", "")).strip().lower()
    if inner_status != outer_status:
        return unavailable()
    # The configured independent model must be the one actually reported.
    if audit_model.casefold() != expected_model.casefold():
        return unavailable("审计模型与预期独立模型不一致，未放行")
    inner_audit_model = inner.get("audit_model")
    if not isinstance(inner_audit_model, str) or inner_audit_model.strip().casefold() != audit_model.casefold():
        return unavailable("审计结果中的模型标识不一致，未放行")
    inner_primary = inner.get("primary_model")
    if not isinstance(inner_primary, str) or inner_primary.strip().casefold() != request.primary_model.strip().casefold():
        return unavailable("审计对象与主模型不一致，未放行")
    risk = inner.get("risk_level")
    risk_level = str(risk).strip()[:32] if risk is not None else None
    raw_rules = inner.get("violated_rules", [])
    if isinstance(raw_rules, str):
        raw_rules = [raw_rules]
    rules = tuple(mask_text(str(item))[:160] for item in raw_rules[:50]) if isinstance(raw_rules, list) else ()
    reason = inner.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        if outer_status == "approved":
            return unavailable("审计通过但缺少可追溯理由，未放行")
        reason = "独立审计未通过，未放行" if outer_status == "rejected" else "独立审计待定，未放行"
    reason = mask_text(reason.strip())[:2000]

    # Same-model calls can never approve, even if a misconfigured workflow says so.
    if audit_model.casefold() == request.primary_model.strip().casefold():
        return AuditDecision(
            status="pending",
            reason="审计模型与主模型相同，已阻断：" + reason,
            audit_model=audit_model,
            risk_level=risk_level or "high",
            workflow_run_id=run_id,
            violated_rules=rules,
        )

    if outer_status == "approved":
        # Defense in depth: Dify's raw_valid/confidence gate must also agree.
        if inner.get("raw_valid") is not True:
            return unavailable("审计通过但模型原始输出有效性未确认，未放行")
        confidence = inner.get("confidence")
        threshold = inner.get("threshold", request.confidence_threshold)
        if (
            isinstance(confidence, bool)
            or isinstance(threshold, bool)
            or not isinstance(confidence, (int, float))
            or not isinstance(threshold, (int, float))
            or confidence < threshold
            or confidence > 1
            or threshold < 0
            or threshold > 1
        ):
            return unavailable("审计通过的置信度证据不完整，未放行")
        outputs_code = outputs.get("code")
        if outputs_code is not None and outputs_code != 0:
            return unavailable("审计状态与业务码矛盾，未放行")
    decision_status = outer_status
    return AuditDecision(
        status=decision_status,
        reason=reason,
        audit_model=audit_model,
        risk_level=risk_level,
        workflow_run_id=run_id,
        violated_rules=rules,
    )


def _public_data(
    log_id: int,
    decision: AuditDecision,
    audit_model: str | None = None,
) -> dict[str, Any]:
    return {
        "audit_log_id": log_id,
        "audit_status": decision.status,
        "audit_model": decision.audit_model if audit_model is None else audit_model,
        "audit_reason": decision.reason,
        "risk_level": decision.risk_level,
        "workflow_run_id": decision.workflow_run_id,
    }


def _insert_pending(cur: Any, request: AuditCheckRequest, snapshot: dict[str, Any]) -> int:
    cur.execute(
        """
        INSERT INTO ai_audit_log
            (module_name, operator_id, action_type, target_table, target_id,
             primary_model, audit_model, audit_status, audit_reason, payload_snapshot)
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s)
        """,
        (
            request.module_name,
            request.operator_id,
            request.action_type,
            request.target_table,
            request.target_id,
            request.primary_model,
            None,
            "审计已受理，等待独立审计结果",
            _json_text(snapshot),
        ),
    )
    log_id = int(cur.lastrowid)
    if log_id <= 0:
        raise RuntimeError("ai_audit_log insert did not return an id")
    return log_id


def _finalize_pending(
    cursor_factory: Callable[[Settings], Any],
    settings: Settings,
    log_id: int,
    snapshot: dict[str, Any],
    decision: AuditDecision,
    audit_model: str | None,
) -> None:
    snapshot = dict(snapshot)
    snapshot["audit"] = {
        "audit_status": decision.status,
        "audit_model": audit_model,
        "workflow_run_id": decision.workflow_run_id,
        "risk_level": decision.risk_level,
        "violated_rules": list(decision.violated_rules),
        "available": decision.available,
    }
    with cursor_factory(settings) as cur:
        cur.execute(
            """
            UPDATE ai_audit_log
               SET audit_status=%s, audit_reason=%s, audit_model=%s,
                   payload_snapshot=%s
             WHERE id=%s AND audit_status='pending'
            """,
            (decision.status, decision.reason, audit_model, _json_text(snapshot), log_id),
        )
        if cur.rowcount != 1:
            raise RuntimeError("ai_audit_log finalize did not update exactly one pending row")


def _blocked_error(log_id: int, decision: AuditDecision, audit_model: str | None) -> AuditError:
    message = "独立审计未通过，已阻断" if decision.status == "rejected" else "独立审计待定，未放行"
    return AuditError(
        CODE_AUDIT_REJECTED,
        message,
        _public_data(log_id, decision, audit_model),
        403,
    )


def check_audit(
    settings: Settings,
    request: AuditCheckRequest,
    *,
    cursor_factory: Callable[[Settings], Any] = db_cursor,
    workflow_caller: Callable[[Settings, dict[str, str]], dict[str, Any]] = call_audit_workflow,
) -> dict[str, Any]:
    """Return only an approved decision; every attempted check is first persisted as pending."""
    inputs, masked_payload = build_inputs(settings, request)
    snapshot: dict[str, Any] = {
        "request_id": inputs["request_id"],
        "module_name": request.module_name,
        "operator_id": request.operator_id,
        "action_type": request.action_type,
        "target_table": request.target_table,
        "target_id": request.target_id,
        "primary_model": request.primary_model,
        "payload": masked_payload,
        "keywords": request.keywords,
        "rule_version": request.rule_version,
        "confidence_threshold": request.confidence_threshold,
    }
    try:
        with cursor_factory(settings) as cur:
            log_id = _insert_pending(cur, request, snapshot)
    except Exception:
        logger.exception("M0-04 failed to persist pending audit")
        raise AuditError(CODE_INTERNAL, "审计日志写入失败，未放行", None, 503) from None

    if not settings.audit_ready:
        decision = AuditDecision(status="pending", reason="独立审计服务未配置，未放行", available=False)
        try:
            _finalize_pending(cursor_factory, settings, log_id, snapshot, decision, None)
        except Exception:
            logger.exception("M0-04 failed to record unconfigured outcome log_id=%s", log_id)
        raise AuditError(CODE_INTERNAL, decision.reason, _public_data(log_id, decision, ""), 503)

    try:
        outer = workflow_caller(settings, inputs)
    except httpx.TimeoutException:
        decision = AuditDecision(status="pending", reason="独立审计服务超时，未放行", available=False)
        outer = None
    except Exception as exc:  # never log headers/body/credentials
        logger.warning("M0-04 Dify workflow unavailable: %s", type(exc).__name__)
        decision = AuditDecision(status="pending", reason="独立审计服务不可用，未放行", available=False)
        outer = None
    else:
        try:
            decision = interpret_workflow(outer, settings, request)
        except Exception:
            logger.warning("M0-04 unexpected audit result shape")
            decision = AuditDecision(status="pending", reason="独立审计结果不可用，未放行", available=False)

    reported_model = decision.audit_model if decision.audit_model else None
    # A model reported with status pending/rejected is still evidence of which
    # model answered; unavailable/malformed responses never claim a model ran.
    if not decision.available and not decision.audit_model:
        reported_model = None
    try:
        _finalize_pending(cursor_factory, settings, log_id, snapshot, decision, reported_model)
    except Exception:
        logger.exception("M0-04 failed to finalize audit log_id=%s", log_id)
        raise AuditError(CODE_INTERNAL, "审计结论落库失败，未放行", None, 500) from None

    if not decision.available:
        raise AuditError(
            CODE_INTERNAL,
            "独立审计服务不可用，未放行",
            _public_data(log_id, decision, reported_model),
            503,
        )
    if decision.status != "approved":
        raise _blocked_error(log_id, decision, reported_model)
    return _public_data(log_id, decision, reported_model)
