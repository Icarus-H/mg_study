"""M1-08 数据脱敏与合规路由。

- POST /reveal：按角色+处理目的+有效授权揭示明文（路径豁免响应脱敏中间件）
- 授权登记/查询/撤销、访问日志查询、留存期配置与清理
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.schemas.compliance import (
    AuthorizationCreateRequest,
    AuthorizationRevokeRequest,
    RetentionCleanupRequest,
    RetentionUpdateRequest,
    RevealRequest,
)
from backend.zenan_service.services.compliance_service import ComplianceService

router = APIRouter(prefix="/api/zenan/compliance", tags=["compliance"])


def _svc(request: Request) -> ComplianceService:
    return request.app.state.compliance_service


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


@router.get("/policy")
def get_policy():
    """角色能力矩阵、留存默认值与脱敏策略说明（供前端/调用方查看）。"""
    return _ok(ComplianceService.policy())


@router.post("/reveal")
def reveal(req: RevealRequest, request: Request):
    """揭示明文联系方式：仅 admin/manager，必须提供 purpose 与有效授权，并写入访问日志。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    data = _svc(request).reveal(
        target_type=req.target_type,
        target_id=req.target_id,
        fields=req.fields,
        purpose=req.purpose,
        operator_id=operator_id,
        operator_role=operator_role,
    )
    return _ok(data)


@router.get("/retention")
def list_retention(request: Request):
    """列出生效中的留存期配置（自动补齐默认类型）。"""
    return _ok(_svc(request).list_retention())


@router.put("/retention/{data_type}")
def update_retention(data_type: str, req: RetentionUpdateRequest, request: Request):
    """更新某类数据的留存天数（admin/manager）。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    return _ok(
        _svc(request).update_retention(
            data_type,
            retention_days=req.retention_days,
            enabled=req.enabled,
            operator_id=operator_id,
            operator_role=operator_role,
            purpose=req.purpose,
        )
    )


@router.post("/retention/cleanup")
def cleanup_retention(req: RetentionCleanupRequest, request: Request):
    """按留存期清理过期原始文件与日志：dry_run 默认 true；真正删除需 admin。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    return _ok(
        _svc(request).cleanup_retention(
            dry_run=req.dry_run,
            data_types=req.data_types,
            operator_id=operator_id,
            operator_role=operator_role,
            purpose=req.purpose,
        )
    )


@router.post("/authorizations")
def create_authorization(req: AuthorizationCreateRequest, request: Request):
    """登记客户数据使用授权（admin/manager）。"""
    actor = getattr(request.state, "actor", None)
    operator_id, operator_role = bind_identity(
        actor, req.operator_id, req.operator_role, default_role="employee"
    )
    return _ok(
        _svc(request).create_authorization(
            subject_type=req.subject_type,
            subject_id=req.subject_id,
            auth_type=req.auth_type,
            auth_ref=req.auth_ref,
            scope=req.scope,
            granted_by=actor.user_id if actor is not None else req.granted_by,
            granted_at=req.granted_at,
            expires_at=req.expires_at,
            remark=req.remark,
            operator_id=operator_id,
            operator_role=operator_role,
            purpose=req.purpose,
        )
    )


@router.get("/authorizations")
def list_authorizations(
    request: Request,
    operator_role: str | None = Query(default=None, description="认证开启时由登录态角色覆盖"),
    subject_type: str | None = Query(default=None),
    subject_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=100),
):
    _, operator_role = bind_identity(
        getattr(request.state, "actor", None), None, operator_role, default_role="employee"
    )
    return _ok(
        _svc(request).list_authorizations(
            operator_role=operator_role,
            subject_type=subject_type,
            subject_id=subject_id,
            status=status,
            limit=limit,
        )
    )


@router.post("/authorizations/{authorization_id}/revoke")
def revoke_authorization(
    authorization_id: int, req: AuthorizationRevokeRequest, request: Request
):
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role, default_role="employee"
    )
    return _ok(
        _svc(request).revoke_authorization(
            authorization_id,
            operator_id=operator_id,
            operator_role=operator_role,
            purpose=req.purpose,
        )
    )


@router.get("/access-logs")
def list_access_logs(
    request: Request,
    operator_role: str | None = Query(default=None, description="认证开启时由登录态角色覆盖"),
    action: str | None = Query(default=None),
    target_table: str | None = Query(default=None),
    target_id: str | None = Query(default=None),
    operator_id: int | None = Query(default=None),
    limit: int = Query(default=100),
):
    # 这里的 operator_id 是“筛选被审计的操作人”，不是调用者身份；调用者角色由登录态决定。
    _, call_role = bind_identity(
        getattr(request.state, "actor", None), None, operator_role, default_role="employee"
    )
    return _ok(
        _svc(request).list_access_logs(
            operator_role=call_role,
            action=action,
            target_table=target_table,
            target_id=target_id,
            operator_id=operator_id,
            limit=limit,
        )
    )
