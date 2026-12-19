"""M1-07 客户查重请求模型。"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class DedupeCheckRequest(BaseModel):
    """按姓名 + 手机号查重（只读，不写库）。"""

    model_config = ConfigDict(extra="ignore")

    customer_name: str | None = Field(default=None, max_length=64)
    contact_info: str | None = Field(default=None, max_length=128)
    exclude_lead_id: int | None = Field(default=None, gt=0)
    limit: int = Field(default=20, ge=1, le=200)


class DedupeBatchItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    customer_name: str | None = Field(default=None, max_length=64)
    contact_info: str | None = Field(default=None, max_length=128)
    exclude_lead_id: int | None = Field(default=None, gt=0)


class DedupeBatchRequest(BaseModel):
    """批量查重：输入多组姓名/联系方式，逐组返回候选。"""

    model_config = ConfigDict(extra="ignore")

    items: list[DedupeBatchItem] = Field(min_length=1, max_length=100)
    limit: int = Field(default=20, ge=1, le=200)
