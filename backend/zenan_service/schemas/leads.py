"""M3-01/M3-02/M3-03 意向客户录入与查询请求模型。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class LeadIntakePreviewRequest(BaseModel):
    """M3-01 意向客户录入预览（只读，不写库）。"""

    model_config = ConfigDict(extra="ignore")

    text: str | None = Field(default=None, max_length=20000)
    fields: dict[str, Any] | None = None
    operator_id: int = Field(gt=0)
    operator_role: str = Field(default="employee")
    owner_employee_id: int | None = Field(default=None, gt=0)
    source_channel: str | None = Field(default=None, max_length=64)


class LeadSearchRequest(BaseModel):
    """M3-02 意向客户自然语言查询。"""

    model_config = ConfigDict(extra="ignore")

    query: str = Field(min_length=1, max_length=200)
    operator_id: int = Field(gt=0)
    operator_role: str = Field(default="employee")
    limit: int = Field(default=20, ge=1, le=200)


class LeadStatusHistoryRequest(BaseModel):
    """M3-03 线索状态历史查询（只读）。"""

    model_config = ConfigDict(extra="ignore")

    operator_id: int = Field(gt=0)
    operator_role: str = Field(default="employee")
