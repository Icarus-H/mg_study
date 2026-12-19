"""M3-02 自然语言查询解析通道：调用 Dify 工作流 EX-07_lead_query_parse（blocking 模式）。

规则解析打底（稳定可预测），LLM 只补漏：识别规则没抓住的过滤条件与意图；
冲突时规则优先，权限（可见范围）始终由服务端强制，LLM 不参与权限判定。
失败时上层只用规则解析结果，不阻断查询。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.zenan_service.config import Settings
from backend.zenan_service.services.dify_workflow_common import (
    call_dify_workflow,
    parse_workflow_json,
)

QUERY_FILTER_KEYS = (
    "name",
    "phone",
    "status",
    "country",
    "keyword",
    "mine",
    "include_followups",
    "sort",
)
QUERY_STATUSES = ("new", "contacting", "qualified", "signed", "lost")


def sanitize_query_parse(raw: Any) -> dict[str, Any] | None:
    """清洗 LLM 查询解析：只保留白名单过滤键，丢弃非法值。"""
    if not isinstance(raw, dict):
        return None
    filters_raw = raw.get("filters") if isinstance(raw.get("filters"), dict) else raw
    filters: dict[str, Any] = {}
    for key in QUERY_FILTER_KEYS:
        if key not in filters_raw:
            continue
        value = filters_raw.get(key)
        if key == "mine" or key == "include_followups":
            if isinstance(value, bool):
                filters[key] = value
        elif key == "status":
            if isinstance(value, str) and value in QUERY_STATUSES:
                filters[key] = value
        elif key == "sort":
            if isinstance(value, str) and value in ("recent", "default"):
                filters[key] = value
        elif isinstance(value, str):
            value = value.strip()
            if value:
                filters[key] = value[:200]
    confidence = raw.get("confidence")
    if not isinstance(confidence, (int, float)):
        confidence = None
    else:
        confidence = max(0.0, min(1.0, float(confidence)))
    return {"filters": filters, "confidence": confidence}


@dataclass
class LeadQueryParseResult:
    mode: str = "mock"
    ok: bool = False
    filters: dict[str, Any] = field(default_factory=dict)
    confidence: float | None = None
    error: str | None = None
    error_message: str | None = None
    model: str = ""
    latency_ms: int = 0
    raw_text: str = ""


class MockLeadQueryClient:
    """离线模式：不调用 Dify，返回空过滤（上层规则解析结果已够用）。"""

    mode = "mock"

    def __init__(self, settings: Settings):
        self.settings = settings

    def parse(self, *, query: str, rule_filters: dict[str, Any] | None = None, operator_id: int | str | None = None) -> LeadQueryParseResult:
        return LeadQueryParseResult(mode="mock", ok=True, filters={}, confidence=None, model="mock")


class DifyLeadQueryClient:
    """真实 Dify 工作流 EX-07 调用：失败不抛异常，上层退回规则解析。"""

    mode = "dify"

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http = http_client

    def parse(
        self,
        *,
        query: str,
        rule_filters: dict[str, Any] | None = None,
        operator_id: int | str | None = None,
    ) -> LeadQueryParseResult:
        result = call_dify_workflow(
            self.settings,
            api_key=self.settings.lead_query_api_key,
            timeout_seconds=self.settings.lead_query_timeout_seconds,
            label="客户查询解析",
            inputs={
                "query": query,
                "rule_filters": json.dumps(rule_filters or {}, ensure_ascii=False),
            },
            user=f"zenan-lead-query-{operator_id or 'system'}",
            http_client=self._http,
        )
        if not result.ok:
            return LeadQueryParseResult(
                mode="dify",
                error=result.error,
                error_message=result.error_message,
                latency_ms=result.latency_ms,
            )
        parsed, raw_text = parse_workflow_json(
            result.outputs, ("query_parse_json", "filters_json", "query_parse")
        )
        cleaned = sanitize_query_parse(parsed)
        if cleaned is None:
            return LeadQueryParseResult(
                mode="dify",
                error="invalid_output",
                error_message="Dify 查询解析工作流没有返回可用的过滤条件",
                latency_ms=result.latency_ms,
                raw_text=raw_text[:2000],
            )
        return LeadQueryParseResult(
            mode="dify",
            ok=True,
            filters=cleaned["filters"],
            confidence=cleaned["confidence"],
            model=str(result.outputs.get("model") or ""),
            latency_ms=result.latency_ms,
            raw_text=raw_text[:2000],
        )
