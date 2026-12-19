"""M5-08 报告看板配置模型。"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ChartType = Literal["number", "line", "bar", "pie", "table"]
DashboardReportType = Literal[
    "customer_ops", "weekly_summary", "complaint_weekly", "psych_weekly"
]


class DashboardWidget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")
    title: str = Field(min_length=1, max_length=100)
    metric_key: str = Field(min_length=1, max_length=64)
    chart_type: ChartType = "number"
    description: str = Field(default="", max_length=300)

    @field_validator("title", "metric_key", "description")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()

    @field_validator("title", "metric_key")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("不能为空白")
        return value


class DashboardConfig(BaseModel):
    """可预览、可保存的看板配置；widgets 的顺序就是渲染顺序。"""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=500)
    report_type: DashboardReportType
    widgets: list[DashboardWidget] = Field(min_length=1, max_length=24)
    filters: list[Literal["report_date"]] = Field(default_factory=lambda: ["report_date"])
    refresh_interval_seconds: int = Field(default=300, ge=0, le=86400)

    @field_validator("title", "description")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("title 不能为空白")
        return value

    @field_validator("widgets")
    @classmethod
    def _unique_widgets(cls, widgets: list[DashboardWidget]) -> list[DashboardWidget]:
        ids = [widget.widget_id for widget in widgets]
        if len(ids) != len(set(ids)):
            raise ValueError("widgets 的 widget_id 不能重复")
        keys = [widget.metric_key for widget in widgets]
        if len(keys) != len(set(keys)):
            raise ValueError("同一看板内 metric_key 不能重复")
        return widgets

    @field_validator("filters")
    @classmethod
    def _unique_filters(cls, filters: list[str]) -> list[str]:
        if len(filters) != len(set(filters)):
            raise ValueError("filters 不能重复")
        return filters


class DashboardSummaryRequest(BaseModel):
    """按需生成看板 AI 解读；只允许指定评估日期，不接收自定义提示词或 SQL。"""

    model_config = ConfigDict(extra="forbid")

    report_date: date | None = None


__all__ = ["DashboardConfig", "DashboardWidget", "DashboardSummaryRequest"]
