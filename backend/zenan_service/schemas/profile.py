"""M1-03 用户画像规则引擎接口模型。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class DimensionPreviewRequest(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    llm_dimensions: dict[str, Any] | None = None
    source_type: str = "agent_chat"


class ProfileEvaluateRequest(BaseModel):
    stage: Literal["potential", "formal"] | None = None
    fields: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    llm_dimensions: dict[str, Any] | None = None
    source_type: str = "agent_chat"
    product_lines: list[str] | None = None
    # M1-03 二期：按主体评估（读取 profile_evidence / 画像缓存并写评估快照）
    subject_type: Literal["potential", "formal"] | None = None
    subject_id: int | None = None
    record_snapshot: bool = True


class DimensionJudgeRequest(BaseModel):
    """M1-03 维度 LLM 判断（EX-09）：只传脱敏字段，返回各维度分与置信度。"""

    fields: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    source_type: str = "agent_chat"
    operator_id: int | None = None


class RuleValidateRequest(BaseModel):
    rule_content: Any = None
    product_line: str | None = None
    rule_name: str | None = None
    match_prompt: str | None = None
    priority: int | None = None
