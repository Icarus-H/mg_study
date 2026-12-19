"""俊杰 M0-04 独立审计客户端（``POST /api/junjie/audit/check``）。

zenan 只调用对方接口并接收真实 ``audit_log_id``，不再直写 ``ai_audit_log``
或直接调用审计 Dify 工作流。远端超时、异常、字段缺失一律返回 error，
由 AuditService 转为不可写库的 pending，绝不本地放行。
"""
from __future__ import annotations

import json
import time
from typing import Any

import httpx

from backend.zenan_service.config import Settings
from backend.zenan_service.services.audit_dify_client import (
    AuditModelResult,
    _to_float,
    _to_list,
)


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


class JunjieAuditClient:
    """调用俊杰 M0-04；仅 code=0 且明确 approved 的响应才携带成功日志编号。"""

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http_client = http_client

    def evaluate(self, inputs: dict[str, str], timeout: float) -> AuditModelResult:
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        def failed(error: str, message: str, **extra: Any) -> AuditModelResult:
            return AuditModelResult(
                error=error,
                error_message=message[:200],
                audit_model=str(extra.pop("audit_model", "") or ""),
                latency_ms=elapsed_ms(),
                **extra,
            )

        url = (self.settings.junjie_audit_url or "").strip()
        if not url:
            return failed(
                "not_configured",
                "俊杰独立审计地址未配置（ZENAN_JUNJIE_AUDIT_URL / JUNJIE_AUDIT_URL）",
            )
        raw_payload = inputs.get("payload_json") or "{}"
        try:
            payload: Any = json.loads(raw_payload)
        except (TypeError, ValueError):
            return failed("bad_input", "写入审计的载荷不是合法 JSON")
        if not isinstance(payload, dict):
            return failed("bad_input", "写入审计的载荷必须是 JSON 对象")

        event: dict[str, Any] = {
            "module_name": inputs.get("module_name") or "zenan",
            "action_type": inputs.get("action_type") or "db_write",
            "target_table": inputs.get("target_table") or "",
            "primary_model": inputs.get("primary_model") or "",
            "payload": payload,
        }
        target_id = _positive_int(inputs.get("target_id"))
        if target_id is not None:
            event["target_id"] = target_id
        operator = _positive_int(inputs.get("operator_id"))
        if operator is not None:
            event["operator_id"] = operator
        request_id = (inputs.get("request_id") or "").strip()
        if request_id:
            event["request_id"] = request_id
        rule_version = (inputs.get("rule_version") or "").strip()
        if rule_version:
            event["rule_version"] = rule_version
        # 俊杰的 AuditCheckRequest 为 extra="forbid"，只发送其 schema 接收的字段；
        # 审计模型由俊杰服务端配置并返回，不能再把本地 ZENAN_AUDIT_MODEL 塞进请求。
        for key in ("keywords", "context_text", "confidence_threshold"):
            value = inputs.get(key)
            if value:
                event[key] = value
        keywords = event.get("keywords")
        if isinstance(keywords, str):
            event["keywords"] = [item.strip() for item in keywords.split(",") if item.strip()]
        if "confidence_threshold" in event:
            threshold = _to_float(event["confidence_threshold"])
            if threshold is None:
                event.pop("confidence_threshold", None)
            else:
                event["confidence_threshold"] = threshold

        request_headers: dict[str, str] = {}
        token = (self.settings.junjie_audit_token or "").strip()
        if token:
            request_headers["X-Audit-Token"] = token

        try:
            if self._http_client is not None:
                response = self._http_client.post(url, json=event, headers=request_headers, timeout=timeout)
            else:
                with httpx.Client(timeout=timeout, trust_env=False) as client:
                    response = client.post(url, json=event, headers=request_headers)
        except httpx.TimeoutException:
            return failed("timeout", "俊杰独立审计接口调用超时")
        except httpx.HTTPError as exc:
            return failed("network", f"俊杰独立审计网络错误: {exc}")

        try:
            body = response.json()
        except ValueError:
            return failed("bad_response", f"俊杰审计响应不是合法 JSON（HTTP {response.status_code}）")
        if not isinstance(body, dict):
            return failed("bad_response", "俊杰审计响应不是 JSON 对象")
        try:
            code = int(body.get("code"))
        except (TypeError, ValueError):
            return failed("bad_response", "俊杰审计响应缺少合法 code")
        data = body.get("data")
        if code not in (0, 4003) or response.status_code >= 500 or (response.status_code >= 400 and code != 4003):
            return failed(
                f"http_{response.status_code}" if response.status_code >= 400 else f"remote_code_{code}",
                str(body.get("message") or "俊杰独立审计返回失败")[:200],
            )
        if code == 4003:
            if not isinstance(data, dict):
                return failed(
                    "remote_code_4003",
                    str(body.get("message") or "俊杰独立审计驳回或服务凭证无效")[:200],
                )
            risk = str(data.get("risk_level") or "").lower() or None
            fields = dict(
                reason=str(
                    data.get("audit_reason") or data.get("reason") or body.get("message") or "俊杰独立审计未放行该操作"
                )[:500],
                violations=_to_list(data.get("violations") or data.get("violated_rules")),
                missing_info=_to_list(data.get("missing_info")),
                suggested_fix=str(data.get("suggested_fix") or "")[:500] or None,
                confidence=_to_float(data.get("confidence")),
                latency_ms=elapsed_ms(),
                audit_log_id=_positive_int(data.get("audit_log_id")),
            )
            # 俊杰 M0-04 的 pending / rejected 都以 HTTP 403 + code 4003 返回；
            # 必须按 data.audit_status 保留 pending，不能让待审状态看起来像已驳回。
            remote_status = str(data.get("audit_status") or data.get("decision") or "rejected").strip().lower()
            if remote_status in ("pending", "needs_human"):
                return AuditModelResult(
                    audit_status="pending",
                    decision="pending",
                    risk_level=risk or "medium",
                    audit_model=str(data.get("audit_model") or "").strip(),
                    **fields,
                )
            return AuditModelResult(
                audit_status="rejected",
                decision="rejected",
                risk_level=risk or "high",
                audit_model=str(data.get("audit_model") or "junjie-audit"),
                **fields,
            )
        if not isinstance(data, dict):
            return failed("bad_response", "俊杰审计响应缺少 data 对象")

        raw_status = str(data.get("audit_status") or "").strip().lower()
        raw_decision = str(data.get("decision") or "").strip().lower()
        log_id = _positive_int(data.get("audit_log_id"))
        remote_model = str(data.get("audit_model") or "").strip()
        reason = str(
            data.get("audit_reason") or data.get("reason") or ""
        ).strip() or None
        violations = _to_list(data.get("violations") or data.get("violated_rules"))
        pending_fields = dict(
            missing_info=_to_list(data.get("missing_info")),
            suggested_fix=str(data.get("suggested_fix") or "").strip() or None,
            confidence=_to_float(data.get("confidence")),
        )

        # 明确驳回：保留对方真实日志编号（若有），用于说明拒绝已留痕。
        if raw_status == "rejected" or raw_decision == "rejected" or (
            raw_status == "approved" and raw_decision not in ("", "approved")
        ):
            return AuditModelResult(
                audit_status="rejected",
                decision="rejected",
                risk_level=str(data.get("risk_level") or "high").lower(),
                reason=reason or "俊杰独立审计驳回该操作",
                violations=violations,
                audit_model=remote_model or "junjie-audit",
                latency_ms=elapsed_ms(),
                audit_log_id=log_id,
                **pending_fields,
            )

        if raw_status == "approved":
            # 正式模式不能接受无真实日志编号、无审计模型或互相矛盾的“批准”。
            if log_id is None:
                return failed(
                    "audit_log_missing",
                    "俊杰审计返回 approved 但缺少有效的 audit_log_id，禁止写库",
                    audit_model=remote_model,
                )
            if not remote_model:
                return failed(
                    "audit_model_missing",
                    "俊杰审计返回 approved 但缺少 audit_model，禁止写库",
                    audit_log_id=log_id,
                )
            confidence = pending_fields["confidence"]
            # 俊杰对已批准事件承担独立判定；未附置信度时按 1.0 进入本地状态映射。
            if confidence is None:
                confidence = 1.0
            return AuditModelResult(
                audit_status="approved",
                decision="approved",
                risk_level=str(data.get("risk_level") or "low").lower(),
                reason=reason or "校验通过",
                violations=violations,
                missing_info=pending_fields["missing_info"],
                suggested_fix=pending_fields["suggested_fix"],
                confidence=confidence,
                audit_model=remote_model,
                latency_ms=elapsed_ms(),
                audit_log_id=log_id,
            )

        if raw_status not in ("", "pending", "needs_human"):
            return failed("bad_response", "俊杰审计响应含未知 audit_status")
        return AuditModelResult(
            audit_status="pending",
            decision=raw_decision or data.get("audit_status") or "needs_human",
            risk_level=str(data.get("risk_level") or "medium").lower(),
            reason=reason or "证据不足，待人工复核",
            violations=violations,
            audit_model=remote_model or "junjie-audit",
            latency_ms=elapsed_ms(),
            audit_log_id=log_id,
            **pending_fields,
        )
