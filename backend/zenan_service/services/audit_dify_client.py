"""审计客户端结果模型、本地 Mock 与旧版 Dify 客户端。

正式模式的审计出口是俊杰 M0-04（见 junjie_audit_client.py）。DifyAuditClient
仅保留给旧版单测/历史诊断，main.create_app 不再把它接入业务请求。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from backend.zenan_service.config import Settings


@dataclass
class AuditModelResult:
    """审计模型返回的原始结果（或错误信息）。"""

    audit_status: str | None = None
    decision: str | None = None
    risk_level: str | None = None
    reason: str | None = None
    violations: list[str] = field(default_factory=list)
    missing_info: list[str] = field(default_factory=list)
    suggested_fix: str | None = None
    confidence: float | None = None
    audit_model: str = ""
    error: str | None = None  # None=成功；否则为 timeout / network / http_<code> / workflow_failed / invalid_json / bad_response / not_configured
    error_message: str = ""
    latency_ms: int = 0
    # 仅俊杰 M0-04 返回的真实 ai_audit_log 编号；旧 Dify 直连不产生该编号。
    audit_log_id: int | None = None


class AuditLLMClient(Protocol):
    def evaluate(self, inputs: dict[str, str], timeout: float) -> AuditModelResult:  # pragma: no cover
        ...


class MockAuditClient:
    """本地联调：不发网络请求，固定返回 approved。"""

    audit_model = "mock-audit"

    def evaluate(self, inputs: dict[str, str], timeout: float) -> AuditModelResult:
        print(f"[MOCK] zenan audit approved: module={inputs.get('module_name')} request_id={inputs.get('request_id')}")
        return AuditModelResult(
            audit_status="approved",
            decision="approved",
            risk_level="low",
            reason="[MOCK] 本地联调自动通过",
            violations=[],
            missing_info=[],
            confidence=1.0,
            audit_model=self.audit_model,
            latency_ms=1,
        )


def _to_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return min(max(number, 0.0), 1.0)


class DifyAuditClient:
    """通过 Dify 工作流 API（/v1/workflows/run）调用审计模型。"""

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http_client = http_client

    def evaluate(self, inputs: dict[str, str], timeout: float) -> AuditModelResult:
        started = time.perf_counter()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        base_url = self.settings.dify_base_url_normalized
        api_key = self.settings.dify_api_key
        if not base_url or not api_key:
            return AuditModelResult(
                error="not_configured",
                error_message="DIFY_BASE_URL / DIFY_API_KEY_ZENAN 未配置",
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )

        url = f"{base_url}/workflows/run"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        body = {
            "inputs": inputs,
            "response_mode": "blocking",
            "user": f"zenan-audit-{inputs.get('operator_id') or 'system'}",
        }
        try:
            if self._http_client is not None:
                response = self._http_client.post(url, json=body, headers=headers, timeout=timeout)
            else:
                with httpx.Client(timeout=timeout) as client:
                    response = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException:
            return AuditModelResult(
                error="timeout",
                error_message="Dify 工作流调用超时",
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )
        except httpx.HTTPError as exc:
            return AuditModelResult(
                error="network",
                error_message=f"Dify 网络错误: {exc}"[:200],
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )

        if response.status_code >= 400:
            return AuditModelResult(
                error=f"http_{response.status_code}",
                error_message=(response.text or "")[:200],
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )

        try:
            data = response.json()
        except ValueError:
            return AuditModelResult(
                error="bad_response",
                error_message="Dify 响应不是合法 JSON",
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )

        run_data = data.get("data") if isinstance(data, dict) else None
        if not isinstance(run_data, dict):
            return AuditModelResult(
                error="bad_response",
                error_message="Dify 响应缺少 data 字段",
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )
        if run_data.get("status") != "succeeded":
            return AuditModelResult(
                error="workflow_failed",
                error_message=str(run_data.get("error") or run_data.get("status") or "workflow failed")[:200],
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )

        outputs = run_data.get("outputs") or {}
        raw_result = outputs.get("audit_result")
        if isinstance(raw_result, dict):
            raw = raw_result
        elif isinstance(raw_result, str):
            try:
                raw = json.loads(raw_result)
            except ValueError:
                return AuditModelResult(
                    error="invalid_json",
                    error_message="audit_result 不是合法 JSON",
                    audit_model=str(outputs.get("audit_model") or self.settings.audit_model_name),
                    latency_ms=elapsed_ms(),
                )
        else:
            return AuditModelResult(
                error="bad_response",
                error_message="Dify 响应缺少 outputs.audit_result",
                audit_model=self.settings.audit_model_name,
                latency_ms=elapsed_ms(),
            )
        if not isinstance(raw, dict):
            return AuditModelResult(
                error="invalid_json",
                error_message="audit_result 不是 JSON 对象",
                audit_model=str(outputs.get("audit_model") or self.settings.audit_model_name),
                latency_ms=elapsed_ms(),
            )

        return AuditModelResult(
            audit_status=str(raw.get("audit_status") or "").strip().lower() or None,
            decision=str(raw.get("decision") or "").strip().lower() or None,
            risk_level=str(raw.get("risk_level") or "").strip().lower() or None,
            reason=str(raw.get("reason") or "").strip() or None,
            violations=_to_list(raw.get("violated_rules")),
            missing_info=_to_list(raw.get("missing_info")),
            suggested_fix=(str(raw.get("suggested_fix")).strip() or None) if raw.get("suggested_fix") else None,
            confidence=_to_float(raw.get("confidence")),
            audit_model=str(outputs.get("audit_model") or self.settings.audit_model_name),
            latency_ms=elapsed_ms(),
        )
