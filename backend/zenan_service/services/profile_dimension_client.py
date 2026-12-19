"""M1-03 画像维度 LLM 判断通道：调用 Dify 工作流 EX-09_profile_dimension_judge（blocking 模式）。

只把脱敏后的画像字段与 14 维问题目录交给 LLM，让它对每个维度给出
``{score: 0-1, confidence: 0-1, reason: str}``；结果交给规则引擎作为 llm_dimensions
信号（置信度由引擎再乘 0.8），不直接改变规则裁决。失败时上层可忽略该信号。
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
from backend.zenan_service.services.profile_dimensions import DIMENSION_BY_KEY, DIMENSIONS
from backend.zenan_service.services.profile_fields import FIELD_ORDER

# 送 LLM 前剔除的身份/联系方式字段
_DROP_KEYS = {"name", "phone", "email", "wechat", "contact_info", "id_card"}


def sanitize_llm_dimensions(raw: Any) -> dict[str, dict[str, Any]] | None:
    """清洗 LLM 维度判断：只保留已知维度，score/confidence 限制在 0-1。"""
    if not isinstance(raw, dict):
        return None
    dims = raw.get("dimensions") if isinstance(raw.get("dimensions"), dict) else raw
    result: dict[str, dict[str, Any]] = {}
    for key, value in dims.items():
        if key not in DIMENSION_BY_KEY or not isinstance(value, dict):
            continue
        score = value.get("score")
        if not isinstance(score, (int, float)):
            continue
        confidence = value.get("confidence", 0.5)
        if not isinstance(confidence, (int, float)):
            confidence = 0.5
        reason = value.get("reason")
        result[key] = {
            "score": max(0.0, min(1.0, float(score))),
            "confidence": max(0.0, min(1.0, float(confidence))),
            "reason": str(reason)[:300] if reason else "",
        }
    return result or None


@dataclass
class ProfileDimensionResult:
    mode: str = "mock"
    ok: bool = False
    dimensions: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str | None = None
    error_message: str | None = None
    model: str = ""
    latency_ms: int = 0
    raw_text: str = ""


class MockProfileDimensionClient:
    """离线模式：不调用 Dify，返回空维度（规则引擎已有规则派生维度）。"""

    mode = "mock"

    def __init__(self, settings: Settings):
        self.settings = settings

    def judge(
        self,
        *,
        fields: dict[str, Any],
        evidence: list[dict[str, Any]] | None = None,
        operator_id: int | str | None = None,
    ) -> ProfileDimensionResult:
        return ProfileDimensionResult(mode="mock", ok=True, model="mock")


class DifyProfileDimensionClient:
    """真实 Dify 工作流 EX-09 调用：失败不抛异常，上层可忽略。"""

    mode = "dify"

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self._http = http_client

    def judge(
        self,
        *,
        fields: dict[str, Any],
        evidence: list[dict[str, Any]] | None = None,
        operator_id: int | str | None = None,
    ) -> ProfileDimensionResult:
        profile: dict[str, Any] = {}
        for key in FIELD_ORDER:
            if key in _DROP_KEYS:
                continue
            value = (fields or {}).get(key)
            if value not in (None, "", [], {}):
                profile[key] = value
        catalog = [
            {"key": d["key"], "name": d["name"], "question": d["question"]}
            for d in DIMENSIONS
        ]
        result = call_dify_workflow(
            self.settings,
            api_key=self.settings.profile_dimension_api_key,
            timeout_seconds=self.settings.profile_dimension_timeout_seconds,
            label="画像维度判断",
            inputs={
                "profile_json": json.dumps(profile, ensure_ascii=False, default=str),
                "dimensions_json": json.dumps(catalog, ensure_ascii=False),
            },
            user=f"zenan-profile-dimension-{operator_id or 'system'}",
            http_client=self._http,
        )
        if not result.ok:
            return ProfileDimensionResult(
                mode="dify",
                error=result.error,
                error_message=result.error_message,
                latency_ms=result.latency_ms,
            )
        parsed, raw_text = parse_workflow_json(
            result.outputs, ("llm_dimensions_json", "dimensions_json", "llm_dimensions")
        )
        cleaned = sanitize_llm_dimensions(parsed)
        if cleaned is None:
            return ProfileDimensionResult(
                mode="dify",
                error="invalid_output",
                error_message="Dify 画像维度判断工作流没有返回可用维度",
                latency_ms=result.latency_ms,
                raw_text=raw_text[:2000],
            )
        return ProfileDimensionResult(
            mode="dify",
            ok=True,
            dimensions=cleaned,
            model=str(result.outputs.get("model") or ""),
            latency_ms=result.latency_ms,
            raw_text=raw_text[:2000],
        )
