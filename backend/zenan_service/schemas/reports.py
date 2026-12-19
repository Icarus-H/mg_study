"""M1-06 结果输出与系统回写 schema。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ReportGenerateRequest(BaseModel):
    subject_type: Literal["potential", "formal"]
    subject_id: int = Field(..., ge=1)
    product_line: str | None = None
    polish: bool = True
    record_snapshot: bool = False
    operator_id: int | None = None


class ReportExportRequest(BaseModel):
    subject_type: Literal["potential", "formal"] | None = None
    subject_ids: list[int] | None = None
    product_line: str | None = None
    polish: bool = False
    operator_id: int | None = None
