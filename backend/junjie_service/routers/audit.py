"""M0-04 audit HTTP endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse

from common import CODE_OK, fail
from config import Settings
from deps import get_settings
from schemas.audit import AuditCheckRequest
from services.audit_service import AuditError, check_audit, verify_service_token

router = APIRouter(prefix="/audit", tags=["M0-04 独立操作审计"])


@router.post("/check", summary="提交独立审计；仅 approved 放行")
def audit_check(
    body: AuditCheckRequest,
    settings: Settings = Depends(get_settings),
    x_audit_token: str | None = Header(default=None, alias="X-Audit-Token"),
):
    try:
        verify_service_token(settings, x_audit_token)
        data = check_audit(settings, body)
    except AuditError as exc:
        return JSONResponse(status_code=exc.http_status, content=fail(exc.code, exc.message, exc.data))
    return JSONResponse(status_code=200, content={"code": CODE_OK, "message": "独立审计通过", "data": data})
