"""M3-01/M3-02/M3-03 意向客户录入、查询与状态历史路由。

- 录入预览只读（不写库）；真正写入走 M3-12 写操作网关
  ``POST /api/zenan/write-ops/preview``（action_id=``crm.lead.create``）→ 用户确认 → confirm。
- 查询/详情按 ``operator_id+operator_role`` 在服务端强制可见范围过滤。
- 状态更新仍走写操作网关（action_id=``crm.lead.update_status``）；
  状态历史由 ``GET /api/zenan/leads/{lead_id}/history`` 读取已执行日志。
- 所有 JSON 响应由全局脱敏中间件统一掩码手机号/邮箱。
"""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Query, Request, UploadFile

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.errors import ValidationFailed
from backend.zenan_service.schemas.leads import (
    LeadIntakePreviewRequest,
    LeadSearchRequest,
    LeadStatusHistoryRequest,
)
from backend.zenan_service.services.lead_service import LeadService
from backend.zenan_service.services.profile_fields import EDUCATION_LABELS, FIELD_ORDER

router = APIRouter(prefix="/api/zenan/leads", tags=["leads"])


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


def _service(request: Request) -> LeadService:
    return request.app.state.lead_service


@router.post("/intake/preview")
def intake_preview(req: LeadIntakePreviewRequest, request: Request):
    """M3-01 录入预览（文本或结构化字段）：抽取、映射、校验、查重提醒、建议写入参数。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    data = _service(request).intake_preview(
        text=req.text,
        fields=req.fields,
        operator_id=operator_id,
        operator_role=operator_role,
        owner_employee_id=req.owner_employee_id,
        source_channel=req.source_channel,
    )
    return _ok(data)


@router.post("/intake/voice/preview")
async def intake_voice_preview(
    request: Request,
    file: UploadFile = File(...),
    operator_id: int | None = Form(None),
    operator_role: str | None = Form(None),
    owner_employee_id: int | None = Form(None),
    source_channel: str | None = Form(None),
):
    """M3-01 语音录入预览：Dify ASR 转写（不落库）→ 文本抽取 → 预览。"""
    settings = request.app.state.settings
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), operator_id, operator_role, default_role="employee"
    )
    content = await file.read()
    if len(content) > settings.max_audio_bytes + 1:
        raise ValidationFailed(
            f"语音文件超过大小上限（{max(1, settings.max_audio_bytes // (1024 * 1024))}MB）"
        )
    data = _service(request).intake_voice_preview(
        content,
        file.filename or "",
        operator_id=operator_id,
        operator_role=operator_role,
        owner_employee_id=owner_employee_id,
        source_channel=source_channel,
    )
    return _ok(data)


@router.get("/search")
def search_leads(
    request: Request,
    query: str = Query(min_length=1, max_length=200),
    operator_id: int | None = Query(None),
    operator_role: str | None = Query(None),
    limit: int = Query(default=20, ge=1, le=200),
):
    """M3-02 自然语言查询（规则解析姓名/手机号/状态/国家/我的客户/最近跟进）。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), operator_id, operator_role, default_role="employee"
    )
    data = _service(request).search_leads(
        query=query,
        operator_id=operator_id,
        operator_role=operator_role,
        limit=limit,
    )
    return _ok(data)


@router.post("/search")
def search_leads_post(req: LeadSearchRequest, request: Request):
    """M3-02 自然语言查询（POST 形式，便于前端传参）。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    data = _service(request).search_leads(
        query=req.query,
        operator_id=operator_id,
        operator_role=operator_role,
        limit=req.limit,
    )
    return _ok(data)


@router.get("")
def list_leads(
    request: Request,
    operator_id: int | None = Query(None),
    operator_role: str | None = Query(None),
    name: str | None = Query(default=None),
    phone: str | None = Query(default=None),
    owner_employee_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    intended_country: str | None = Query(default=None),
    start_time: str | None = Query(default=None),
    end_time: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    mine: bool = Query(default=False),
    include_merged: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """M3-02 结构化查询/列表（按角色可见范围过滤，字段可组合）。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), operator_id, operator_role, default_role="employee"
    )
    data = _service(request).list_leads(
        operator_id=operator_id,
        operator_role=operator_role,
        name=name,
        phone=phone,
        owner_employee_id=owner_employee_id,
        status=status,
        intended_country=intended_country,
        start_time=start_time,
        end_time=end_time,
        keyword=keyword,
        mine=mine,
        include_merged=include_merged,
        limit=limit,
        offset=offset,
    )
    return _ok(data)


@router.get("/{lead_id}")
def get_lead(
    lead_id: int,
    request: Request,
    operator_id: int | None = Query(None),
    operator_role: str | None = Query(None),
):
    """M3-02 客户档案详情：基础信息 + 画像摘要 + 最新研判 + 跟进记录 + 状态历史。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), operator_id, operator_role, default_role="employee"
    )
    data = _service(request).get_lead(
        lead_id,
        operator_id=operator_id,
        operator_role=operator_role,
    )
    return _ok(data)


@router.get("/{lead_id}/history")
def get_lead_history(
    lead_id: int,
    request: Request,
    operator_id: int | None = Query(None),
    operator_role: str | None = Query(None),
):
    """M3-03 状态历史（只读）：来自写操作日志的已执行状态变化记录。"""
    service = _service(request)
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), operator_id, operator_role, default_role="employee"
    )
    session = service.db.session()
    try:
        # 复用详情查询做可见范围校验
        service.get_lead(lead_id, operator_id=operator_id, operator_role=operator_role)
        history = service.status_history(session, int(lead_id))
    finally:
        session.close()
    return _ok({"lead_id": int(lead_id), "total": len(history), "items": history})


@router.post("/{lead_id}/history")
def get_lead_history_post(lead_id: int, req: LeadStatusHistoryRequest, request: Request):
    """M3-03 状态历史（POST 形式）。"""
    service = _service(request)
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    session = service.db.session()
    try:
        service.get_lead(
            lead_id,
            operator_id=operator_id,
            operator_role=operator_role,
        )
        history = service.status_history(session, int(lead_id))
    finally:
        session.close()
    return _ok({"lead_id": int(lead_id), "total": len(history), "items": history})


@router.get("/meta/fields")
def lead_meta_fields():
    """录入预览可用的字段清单（前端表单提示用）。"""
    return _ok(
        {
            "fields": FIELD_ORDER,
            "education_levels": EDUCATION_LABELS,
        }
    )
