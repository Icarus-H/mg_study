"""M1-01 多格式输入路由：文本/语音/文档/表格/导入 record/模板下载。"""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import Response

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.schemas.sources import (
    ImportRecordRequest,
    SourceEnvelope,
    SourceListEnvelope,
    TextInputRequest,
    VoiceResponse,
)
from backend.zenan_service.services.parsers import (
    ParseError,
    template_csv_bytes,
    template_xlsx_bytes,
)
from backend.zenan_service.errors import ValidationFailed

router = APIRouter(prefix="/api/zenan/sources", tags=["sources"])


def _subject_meta(
    *,
    visitor_session_id: str | None = None,
    contact_info: str | None = None,
    source_channel: str | None = None,
    subject_type: str | None = None,
    subject_id: int | None = None,
) -> dict:
    """把可选的主体标识写入 parse_result.meta，供 M1-03 自动证据写入使用。"""
    meta: dict = {}
    if visitor_session_id and str(visitor_session_id).strip():
        meta["visitor_session_id"] = str(visitor_session_id).strip()
    if contact_info and str(contact_info).strip():
        meta["contact_info"] = str(contact_info).strip()
    if source_channel and str(source_channel).strip():
        meta["source_channel"] = str(source_channel).strip()
    if subject_type:
        meta["subject_type"] = subject_type
    if subject_id is not None:
        meta["subject_id"] = int(subject_id)
    return meta


def _read_upload(file: UploadFile, max_bytes: int) -> bytes:
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValidationFailed(f"文件超过大小上限（{max(1, max_bytes // (1024 * 1024))}MB）")
    return content


def _auto_extract(request, data: dict, operator_id: str | None) -> dict:
    """输入落库成功后（默认开启）同步跑规则+LLM 抽取，并把结果写回 parse_result['extraction']。

    抽取失败不影响已落库的 source，只在 parse_result['warnings'] 追加提示。
    """
    if not data or data.get("parse_status") != "success" or not data.get("id"):
        return data
    source_service = request.app.state.source_service
    extraction_service = request.app.state.extraction_service
    sid = data["id"]
    try:
        _, text, segments, record = source_service.get_source_row_data(sid)
        extraction = extraction_service.extract(text, segments=segments, record=record, operator_id=operator_id)
        source_service.save_extraction(sid, extraction)
    except Exception as exc:  # noqa: BLE001 抽取为增强能力，失败不推翻已成功的输入落库
        result = dict(data.get("parse_result") or {})
        warnings = list(result.get("warnings") or [])
        warnings.append(f"同步抽取失败：{str(exc)[:200]}")
        result["warnings"] = warnings
        data["parse_result"] = result
        return data
    result = dict(data.get("parse_result") or {})
    result["extraction"] = extraction
    data["parse_result"] = result
    return data


@router.post("/text", response_model=SourceEnvelope)
def input_text(payload: TextInputRequest, request: Request):
    service = request.app.state.source_service
    operator_id, _ = bind_identity(
        getattr(request.state, "actor", None), payload.operator_id, as_text=True
    )
    data = service.ingest_text(
        payload.content,
        source_type=payload.source_type,
        operator_id=operator_id,
        extra_meta=_subject_meta(
            visitor_session_id=payload.visitor_session_id,
            contact_info=payload.contact_info,
            source_channel=payload.source_channel,
            subject_type=payload.subject_type,
            subject_id=payload.subject_id,
        ),
    )
    if payload.auto_extract:
        data = _auto_extract(request, data, operator_id)
    return {"code": 0, "message": "ok", "data": data}


@router.post("/voice", response_model=VoiceResponse)
def input_voice(
    request: Request,
    file: UploadFile = File(...),
    operator_id: str | None = Form(None),
    auto_extract: bool = Form(True),
    visitor_session_id: str | None = Form(None),
    contact_info: str | None = Form(None),
    source_channel: str | None = Form(None),
    subject_type: str | None = Form(None),
    subject_id: int | None = Form(None),
):
    service = request.app.state.source_service
    settings = request.app.state.settings
    operator_id, _ = bind_identity(
        getattr(request.state, "actor", None), operator_id, as_text=True
    )
    content = _read_upload(file, settings.max_audio_bytes)
    data = service.ingest_voice(
        content,
        file.filename,
        operator_id=operator_id,
        extra_meta=_subject_meta(
            visitor_session_id=visitor_session_id,
            contact_info=contact_info,
            source_channel=source_channel,
            subject_type=subject_type,
            subject_id=subject_id,
        ),
    )
    if auto_extract:
        data = _auto_extract(request, data, operator_id)
    return {"code": 0, "message": "ok", "data": data}


@router.post("/file")
def input_file(
    request: Request,
    file: UploadFile = File(...),
    operator_id: str | None = Form(None),
    auto_extract: bool = Form(True),
    visitor_session_id: str | None = Form(None),
    contact_info: str | None = Form(None),
    source_channel: str | None = Form(None),
    subject_type: str | None = Form(None),
    subject_id: int | None = Form(None),
):
    """上传 txt/md/docx/pdf 返回单条 source；上传 xlsx/csv 每行落一条 source 返回 items。"""
    service = request.app.state.source_service
    settings = request.app.state.settings
    operator_id, _ = bind_identity(
        getattr(request.state, "actor", None), operator_id, as_text=True
    )
    content = _read_upload(file, settings.max_upload_bytes)
    name = (file.filename or "").lower()
    extra_meta = _subject_meta(
        visitor_session_id=visitor_session_id,
        contact_info=contact_info,
        source_channel=source_channel,
        subject_type=subject_type,
        subject_id=subject_id,
    )
    if name.endswith(".xlsx") or name.endswith(".csv"):
        data = service.ingest_spreadsheet(
            content, file.filename, operator_id=operator_id, extra_meta=extra_meta
        )
        return {"code": 0, "message": "ok", "data": data}
    data = service.ingest_document(
        content, file.filename, operator_id=operator_id, extra_meta=extra_meta
    )
    if auto_extract:
        data = _auto_extract(request, data, operator_id)
    return {"code": 0, "message": "ok", "data": data}


@router.post("/import", response_model=SourceEnvelope)
def input_import(payload: ImportRecordRequest, request: Request):
    service = request.app.state.source_service
    operator_id, _ = bind_identity(
        getattr(request.state, "actor", None), payload.operator_id, as_text=True
    )
    data = service.ingest_import_row(
        payload.record,
        operator_id=operator_id,
        extra_meta=_subject_meta(
            visitor_session_id=payload.visitor_session_id,
            contact_info=payload.contact_info,
            source_channel=payload.source_channel,
            subject_type=payload.subject_type,
            subject_id=payload.subject_id,
        ),
    )
    if payload.auto_extract:
        data = _auto_extract(request, data, operator_id)
    return {"code": 0, "message": "ok", "data": data}


@router.get("", response_model=SourceListEnvelope)
def list_sources(
    request: Request,
    operator_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
):
    service = request.app.state.source_service
    data = service.list_sources(operator_id=operator_id, limit=limit)
    return {"code": 0, "message": "ok", "data": data}


@router.get("/templates/profile.csv")
def template_csv():
    content = template_csv_bytes()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="profile_import_template.csv"'},
    )


@router.get("/templates/profile.xlsx")
def template_xlsx():
    content = template_xlsx_bytes()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="profile_import_template.xlsx"'},
    )


@router.get("/{source_id}", response_model=SourceEnvelope)
def get_source(source_id: str, request: Request):
    service = request.app.state.source_service
    data = service.get_source(source_id)
    return {"code": 0, "message": "ok", "data": data}
