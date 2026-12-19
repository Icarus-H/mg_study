"""M1-01 多格式输入 source 相关的请求/响应 schema。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

SourceType = Literal["text", "pdf_resume", "excel", "import", "manual"]


class SourceData(BaseModel):
    id: str
    source_type: str
    file_name: str | None = None
    parse_status: str
    parse_result: dict[str, Any] | None = None
    parse_error: str | None = None
    operator_id: str = ""
    create_time: datetime | None = None


class SourceEnvelope(BaseModel):
    code: int = 0
    message: str = "ok"
    data: SourceData


class TextInputRequest(BaseModel):
    content: str = Field(min_length=1, max_length=200000)
    source_type: Literal["text", "manual"] = "text"
    operator_id: str | None = None
    auto_extract: bool = True
    # M1-03 二期：抽取落库时自动绑定证据主体（均可选，缺省按会话/联系方式解析）
    visitor_session_id: str | None = None
    contact_info: str | None = None
    source_channel: str | None = None
    subject_type: Literal["potential", "formal"] | None = None
    subject_id: int | None = None


class VoiceInputData(BaseModel):
    id: str
    source_type: str = "text"
    file_name: str | None = None
    parse_status: str
    transcript: str | None = None
    language: str | None = None
    asr_model: str | None = None
    parse_result: dict[str, Any] | None = None
    parse_error: str | None = None
    operator_id: str = ""
    create_time: datetime | None = None


class VoiceResponse(BaseModel):
    code: int = 0
    message: str = "ok"
    data: VoiceInputData


class ImportRecordRequest(BaseModel):
    record: dict[str, Any] = Field(description="已解析好的 record 字典，如 {\"姓名\":\"李雷\",\"手机号\":\"13800000000\"}")
    operator_id: str | None = None
    auto_extract: bool = True
    visitor_session_id: str | None = None
    contact_info: str | None = None
    source_channel: str | None = None
    subject_type: Literal["potential", "formal"] | None = None
    subject_id: int | None = None


class ExcelRowItem(BaseModel):
    row_number: int
    source_id: str | None = None
    parse_status: str
    fields: dict[str, Any] | None = None
    parse_error: str | None = None


class ExcelResponseData(BaseModel):
    source_type: str = "excel"
    total: int
    items: list[ExcelRowItem]


class ExcelEnvelope(BaseModel):
    code: int = 0
    message: str = "ok"
    data: ExcelResponseData


class SourceListRequest(BaseModel):
    operator_id: str | None = None
    limit: int = Field(default=50, ge=1, le=500)


class SourceListData(BaseModel):
    total: int
    items: list[SourceData]


class SourceListEnvelope(BaseModel):
    code: int = 0
    message: str = "ok"
    data: SourceListData
