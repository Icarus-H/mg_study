"""M1-10 批量任务与失败处理 schema。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

JobType = Literal["extract_source", "evaluate_subject", "generate_report"]


class BatchJobCreateRequest(BaseModel):
    job_type: JobType
    items: list[dict[str, Any]] = Field(..., min_length=1, max_length=1000)
    params: dict[str, Any] | None = None
    run_async: bool = True
    created_by: int | None = None
    created_role: str | None = None


class BatchRetryRequest(BaseModel):
    item_ids: list[int] | None = None
    run_async: bool = True
