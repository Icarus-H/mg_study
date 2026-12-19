"""M3-01 口语化录入解析通道：调用 Dify 工作流 EX-08_lead_intake（blocking 模式）。

在 EX-02 通用抽取之上做线索录入专用补充：补全线索字段、给出置信度与追问问题。
只读预览，不写库；真正写入仍走 M3-12 写操作网关（preview→confirm→audit→execute）。
合并优先级：显式传入 fields > EX-08 > EX-02。失败时上层退回 EX-02/规则结果。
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

LEAD_INTAKE_FIELD_KEYS = (
    "name",
    "phone",
    "email",
    "gender",
    "age",
    "education",
    "intended_country",
    "intended_major",
    "source_channel",
    "budget",
    "timeline",
    "language_scores",
    "core_demand",
    "profile_summary",
)


def sanitize_lead_intake(raw: Any) -> dict[str, Any] | None:
    """清洗 LLM 录入解析输出：白名单字段、追问列表、置信度。"""
    if not isinstance(raw, dict):
        return None
    fields_raw = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
    fields: dict[str, Any] = {}
    for key in LEAD_INTAKE_FIELD_KEYS:
        value = fields_raw.get(key)
        if value in (None, "", [], {}):
            continue
        if isinstance(value, (dict, list)):
            fields[key] = value
        elif isinstance(value, str):
            text = value.strip()
            if text:
                fields[key] = text[:500]
        else:
            fields[key] = value
    if not fields and not raw.get("follow_up_questions"):
        return None
    confidence = raw.get("confidence")
    if not isinstance(confidence, (int, float)):
        confidence = None
    else:
        confidence = max(0.0, min(1.0, float(confidence)))
    missing = raw.get("missing_fields")
    if not isinstance(missing, list):
        missing = []
    questions = raw.get("follow_up_questions")
    if not isinstance(questions, list):
        questions = []
    return {
        "fields": fields,
        "confidence": confidence,
        "missing_fields": [str(m)[:60] for m in missing if m][:10],
        "follow_up_questions": [str(q)[:200] for q in questions if q][:10],
    }


@dataclass
class LeadIntakeResult:
    mode: str = "mock"
    ok: bool = False
    fields: dict[str, Any] = field(default_factory=dict)
    confidence: float | None = None
    missing_fields: list[str] = field(default_factory=list)
    follow_up_questions: list[str] = field(default_factory=list)
    error: str | None = None
    error_message: str | None = None
    model: str = ""
    latency_ms: int = 0
    raw_text: str = ""


class MockLeadIntakeClient:
    """离线模式：不调用 Dify，返回空补充（EX-02/规则结果已足够）。"""

    mode = "mock"

    def __init__(self, settings: Settings):
        self.settings = settings

    def parse(
        self,
        *,
        text: str,
        fields_hint: dict[str, Any] | None = None,
        operator_id: int | str | None = None,
    ) -> LeadIntakeResult:
        return LeadIntakeResult(mode="mock", ok=True, model="mock")


class DifyLeadIntakeClient:
    """真实 Dify 工作流 EX-08 调用：失败不抛异常，上层退回 EX-02/规则结果。"""

    mode = "dify"

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http = http_client

    def parse(
        self,
        *,
        text: str,
        fields_hint: dict[str, Any] | None = None,
        operator_id: int | str | None = None,
    ) -> LeadIntakeResult:
        result = call_dify_workflow(
            self.settings,
            api_key=self.settings.lead_intake_api_key,
            timeout_seconds=self.settings.lead_intake_timeout_seconds,
            label="客户录入解析",
            inputs={
                "text": text[:8000],
                "fields_hint": json.dumps(fields_hint or {}, ensure_ascii=False),
            },
            user=f"zenan-lead-intake-{operator_id or 'system'}",
            http_client=self._http,
        )
        if not result.ok:
            return LeadIntakeResult(
                mode="dify",
                error=result.error,
                error_message=result.error_message,
                latency_ms=result.latency_ms,
            )
        parsed, raw_text = parse_workflow_json(
            result.outputs, ("lead_intake_json", "intake_json", "lead_intake")
        )
        cleaned = sanitize_lead_intake(parsed)
        if cleaned is None:
            return LeadIntakeResult(
                mode="dify",
                error="invalid_output",
                error_message="Dify 客户录入解析工作流没有返回可用结果",
                latency_ms=result.latency_ms,
                raw_text=raw_text[:2000],
            )
        return LeadIntakeResult(
            mode="dify",
            ok=True,
            fields=cleaned["fields"],
            confidence=cleaned["confidence"],
            missing_fields=cleaned["missing_fields"],
            follow_up_questions=cleaned["follow_up_questions"],
            model=str(result.outputs.get("model") or ""),
            latency_ms=result.latency_ms,
            raw_text=raw_text[:2000],
        )
