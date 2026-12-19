"""M3-12 写操作安全路由：通用写操作网关（预案 / 确认 / 查询 / 取消 / 补偿）。

接口前缀 /api/zenan/write-ops。confirm 由编排层在用户新一轮消息确认后调用，
不得注册为 LLM 可自由调用的工具。
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.schemas.write_ops import (
    CancelWriteRequest,
    CompensateProposeRequest,
    ConfirmWriteRequest,
    ProposeWriteRequest,
)
from backend.zenan_service.services.write_ops_service import WriteOpsService

router = APIRouter(prefix="/api/zenan/write-ops", tags=["write-ops"])


def _svc(request: Request) -> WriteOpsService:
    return request.app.state.write_ops_service


def _bound_request(req, request: Request):
    """以统一登录态覆盖写入预案/确认/取消中的自称操作人和角色。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    if operator_id == req.operator_id and operator_role == req.operator_role:
        return req
    return req.model_copy(update={"operator_id": operator_id, "operator_role": operator_role})


@router.get("/catalog")
def write_ops_catalog(request: Request):
    """列出可接入的写操作 Action（供编排层 / 文档 / 前端展示）。"""
    return {"code": 0, "message": "ok", "data": {"actions": _svc(request).catalog()}}


@router.post("/preview")
def write_ops_preview(req: ProposeWriteRequest, request: Request):
    outcome = _svc(request).propose(_bound_request(req, request))
    return JSONResponse(status_code=outcome.http_status, content=outcome.to_body())


@router.post("/confirm")
def write_ops_confirm(req: ConfirmWriteRequest, request: Request):
    outcome = _svc(request).confirm(_bound_request(req, request))
    return JSONResponse(status_code=outcome.http_status, content=outcome.to_body())


@router.post("/cancel")
def write_ops_cancel(req: CancelWriteRequest, request: Request):
    outcome = _svc(request).cancel(_bound_request(req, request))
    return JSONResponse(status_code=outcome.http_status, content=outcome.to_body())


@router.post("/compensate/preview")
def write_ops_compensate_preview(req: CompensateProposeRequest, request: Request):
    outcome = _svc(request).propose_compensation(_bound_request(req, request))
    return JSONResponse(status_code=outcome.http_status, content=outcome.to_body())


@router.get("/{request_id}")
def write_ops_get(request_id: str, request: Request):
    outcome = _svc(request).get(request_id)
    return JSONResponse(status_code=outcome.http_status, content=outcome.to_body())
