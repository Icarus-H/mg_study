"""Request contract for M0-04 independent audit."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AuditAction = Literal["db_write", "db_read", "llm_audit", "manual_override", "high_risk"]


def _nonblank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("不能为空白")
    return value


class AuditCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    module_name: str = Field(min_length=1, max_length=64)
    operator_id: int = Field(ge=1)
    action_type: AuditAction
    target_table: str = Field(min_length=1, max_length=64)
    target_id: int | None = Field(default=None, ge=1)
    primary_model: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any]
    keywords: list[str] = Field(default_factory=list, max_length=50)
    context_text: str | None = Field(default=None, max_length=4000)
    rule_version: str = Field(default="v1", min_length=1, max_length=64)
    confidence_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    request_id: str | None = Field(default=None, max_length=64)

    @field_validator("module_name", "target_table", "primary_model", "rule_version")
    @classmethod
    def validate_nonblank(cls, value: str) -> str:
        return _nonblank(value)

    @field_validator("request_id")
    @classmethod
    def validate_request_id(cls, value: str | None) -> str | None:
        return _nonblank(value) if value is not None else None

    @field_validator("keywords")
    @classmethod
    def validate_keywords(cls, value: list[str]) -> list[str]:
        result = []
        for item in value:
            item = item.strip()
            if not item or len(item) > 64:
                raise ValueError("关键词长度须为 1~64")
            result.append(item)
        return result

    @field_validator("payload")
    @classmethod
    def validate_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(value, ensure_ascii=False, allow_nan=False)) > 65536:
            raise ValueError("payload 过大")
        return value
