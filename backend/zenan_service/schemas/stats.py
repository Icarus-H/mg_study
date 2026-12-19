"""M1-09 效果统计与规则迭代 API 请求模型。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class BacktestRequest(BaseModel):
    rule_id: int | None = None
    rule_content: dict[str, Any] | None = None
    product_line: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    latest_only: bool = True
    sample_limit: int = Field(default=20, ge=1, le=200)
