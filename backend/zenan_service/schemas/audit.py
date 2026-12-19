"""独立模型审计的请求 / 响应模型。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ActionType = Literal["db_write", "db_read", "llm_audit", "manual_override", "high_risk"]


class AuditRequest(BaseModel):
    """来自业务模块（M1/M2/M3...）的审计请求。"""

    model_config = ConfigDict(extra="ignore")

    module_name: str = Field(min_length=1, max_length=64)
    operator_id: int | None = None
    action_type: ActionType
    target_table: str | None = Field(default=None, max_length=64)
    target_id: int | None = None
    primary_model: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


class AuditData(BaseModel):
    """审计结论。audit_status 只有 approved 才允许调用方继续执行写库。"""

    audit_status: Literal["approved", "rejected", "pending"]
    audit_model: str
    audit_reason: str
    risk_level: Literal["low", "medium", "high"] = "medium"
    violations: list[str] = Field(default_factory=list)
    suggested_fix: str | None = None
    confidence: float | None = None
    latency_ms: int = 0
    request_id: str | None = None
    prompt_version: str = "audit_system_v2"
    truncated: bool = False
    audit_log_id: int | None = None
