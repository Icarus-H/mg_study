"""M1-05 人工复核与改判 API 请求模型。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ReviewConfigUpdateRequest(BaseModel):
    operator_id: int
    operator_role: str
    enabled: bool | None = None
    sample_rate: float | None = None
    product_line: str | None = None
    sample_mode: str | None = None
    confidence_threshold: float | None = None


class ReviewSampleRequest(BaseModel):
    operator_id: int
    operator_role: str
    limit: int = Field(default=20, ge=1, le=200)
    sample_mode: str | None = None
    sample_rate: float | None = None
    product_line: str | None = None
    confidence_threshold: float | None = None


class ReviewCreateRequest(BaseModel):
    subject_type: str
    subject_id: int
    operator_id: int
    operator_role: str
    product_line: str | None = None


class RuleEditDraftRequest(BaseModel):
    operator_id: int
    operator_role: str
    instruction: str
    proposed_rule_content: dict[str, Any] | None = None
