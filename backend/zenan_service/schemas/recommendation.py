"""M1-04 产品推荐 schema。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class RecommendRequest(BaseModel):
    fields: dict[str, Any] | None = None
    evidence: list[Any] | None = None
    llm_dimensions: dict[str, Any] | None = None
    source_type: str = "agent_chat"
    stage: Literal["potential", "formal"] | None = None
    product_lines: list[str] | None = None
    subject_type: Literal["potential", "formal"] | None = None
    subject_id: int | None = None
    top_n: int = Field(default=3, ge=1, le=10)
    view: Literal["external", "internal"] = "external"
    include_not_matched: bool = False
    include_details: bool = True
    record_snapshot: bool = False
