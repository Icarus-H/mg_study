"""Dify 工作流（blocking 模式）公共调用：统一超时/网络/HTTP/结构错误处理。

供 EX-06~EX-09 等只读 LLM 增强通道复用：任何失败都返回 ``ok=False`` 的结果对象，
由上层降级到规则/模板结果，不抛异常、不阻断主流程。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.zenan_service.config import Settings
from backend.zenan_service.services.dify_extract_client import parse_llm_json


@dataclass
class WorkflowCallResult:
    ok: bool = False
    outputs: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    error_message: str | None = None
    latency_ms: int = 0
    raw_text: str = ""


def call_dify_workflow(
    settings: Settings,
    *,
    api_key: str,
    timeout_seconds: float,
    label: str,
    inputs: dict[str, Any],
    user: str,
    http_client: httpx.Client | None = None,
) -> WorkflowCallResult:
    """POST ``{base}/workflows/run``（blocking），返回 outputs 或错误。"""
    started = time.perf_counter()
    base = settings.dify_base_url_normalized
    if not base or not api_key:
        return WorkflowCallResult(
            ok=False,
            error="not_configured",
            error_message=f"未配置 Dify {label} 应用地址或 Key",
        )
    payload = {"inputs": inputs, "response_mode": "blocking", "user": user}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    url = f"{base}/workflows/run"
    try:
        if http_client is not None:
            resp = http_client.post(url, json=payload, headers=headers, timeout=timeout_seconds)
        else:
            with httpx.Client(timeout=timeout_seconds) as client:
                resp = client.post(url, json=payload, headers=headers)
    except httpx.TimeoutException:
        return WorkflowCallResult(
            ok=False,
            error="timeout",
            error_message=f"Dify {label} 工作流调用超时",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except httpx.HTTPError as exc:
        return WorkflowCallResult(
            ok=False,
            error="network",
            error_message=f"Dify {label} 工作流网络异常: {exc}",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    latency = int((time.perf_counter() - started) * 1000)
    if resp.status_code != 200:
        return WorkflowCallResult(
            ok=False,
            error=f"http_{resp.status_code}",
            error_message=f"Dify {label} 工作流返回 HTTP {resp.status_code}: {resp.text[:200]}",
            latency_ms=latency,
        )
    try:
        body = resp.json()
    except ValueError:
        return WorkflowCallResult(
            ok=False, error="bad_response", error_message=f"Dify {label} 工作流返回不是 JSON", latency_ms=latency
        )
    if not isinstance(body, dict):
        return WorkflowCallResult(
            ok=False, error="bad_response", error_message=f"Dify {label} 工作流返回结构异常", latency_ms=latency
        )
    data = body.get("data") or {}
    if not isinstance(data, dict) or data.get("status") != "succeeded":
        err = body.get("message") or (data.get("error") if isinstance(data, dict) else None) or "工作流执行失败"
        return WorkflowCallResult(
            ok=False, error="workflow_failed", error_message=str(err)[:300], latency_ms=latency
        )
    outputs = data.get("outputs") or {}
    if not isinstance(outputs, dict):
        return WorkflowCallResult(
            ok=False, error="bad_response", error_message=f"Dify {label} 工作流 outputs 结构异常", latency_ms=latency
        )
    return WorkflowCallResult(ok=True, outputs=outputs, latency_ms=latency)


def parse_workflow_json(outputs: dict[str, Any], keys: tuple[str, ...]) -> tuple[Any, str]:
    """按候选 key 顺序取 outputs 中的 JSON（字符串或对象），返回 (parsed, raw_text)。"""
    raw: Any = None
    for key in keys:
        if outputs.get(key) is not None:
            raw = outputs[key]
            break
    if raw is None:
        return None, ""
    if isinstance(raw, str):
        parsed = parse_llm_json(raw)
        if parsed is None:
            try:
                import json

                parsed = json.loads(raw)
            except ValueError:
                parsed = None
        return parsed, raw
    if isinstance(raw, (dict, list)):
        return raw, str(raw)[:2000]
    return None, str(raw)[:2000]
