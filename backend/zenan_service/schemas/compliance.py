"""M1-08 数据脱敏与合规请求模型。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class RevealRequest(BaseModel):
    target_type: str = Field(description="lead | potential | formal | source")
    target_id: int
    fields: list[str] | None = Field(default=None, description="不传则揭示该类型全部可揭示字段")
    purpose: str = Field(description="处理目的（必填，写入访问日志）")
    operator_id: int | None = None
    operator_role: str = Field(description="admin | manager | team_leader | employee | student")


class AuthorizationCreateRequest(BaseModel):
    subject_type: str = "lead"
    subject_id: int | None = None
    auth_type: str = "service_scope"
    auth_ref: str | None = None
    scope: str | None = "contact"
    granted_by: str | None = None
    granted_at: datetime | None = None
    expires_at: datetime | None = None
    remark: str | None = None
    purpose: str | None = None
    operator_id: int | None = None
    operator_role: str


class AuthorizationRevokeRequest(BaseModel):
    purpose: str | None = None
    operator_id: int | None = None
    operator_role: str


class RetentionUpdateRequest(BaseModel):
    retention_days: int = Field(ge=1, le=3650)
    enabled: bool = True
    purpose: str | None = None
    operator_id: int | None = None
    operator_role: str


class RetentionCleanupRequest(BaseModel):
    dry_run: bool = True
    data_types: list[str] | None = None
    purpose: str | None = None
    operator_id: int | None = None
    operator_role: str
