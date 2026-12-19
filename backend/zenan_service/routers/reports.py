"""M1-06 结果输出路由：单客户研判报告、批量 Excel 导出。

合格客户回写 CRM 线索并分配跟进人走 M3-12 通用写操作网关：
``POST /api/zenan/write-ops/preview``（action_id=``crm.lead.upsert_from_report``）
→ 用户确认 → ``POST /api/zenan/write-ops/confirm``。
"""
from __future__ import annotations

import io
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.schemas.reports import ReportExportRequest, ReportGenerateRequest
from backend.zenan_service.services.report_service import ReportService

router = APIRouter(prefix="/api/zenan/reports", tags=["reports"])


def _svc(request: Request) -> ReportService:
    return request.app.state.report_service


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


@router.post("/generate")
def generate_report(req: ReportGenerateRequest, request: Request):
    """生成单客户研判报告并保存一版（customer_report）。"""
    operator_id, _ = bind_identity(getattr(request.state, "actor", None), req.operator_id)
    data = _svc(request).generate_report(
        subject_type=req.subject_type,
        subject_id=req.subject_id,
        product_line=req.product_line,
        polish=req.polish,
        record_snapshot=req.record_snapshot,
        operator_id=operator_id,
    )
    return _ok(data)


@router.post("/export")
def export_reports(req: ReportExportRequest, request: Request):
    """批量导出研判结果 Excel（列口径固定，见 EXPORT_COLUMNS）。"""
    operator_id, _ = bind_identity(getattr(request.state, "actor", None), req.operator_id)
    content, filename, row_count = _svc(request).export_excel(
        subject_type=req.subject_type,
        subject_ids=req.subject_ids,
        product_line=req.product_line,
        polish=req.polish,
        operator_id=operator_id,
    )
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "X-Report-Row-Count": str(row_count),
    }
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )


@router.get("")
def list_reports(
    request: Request,
    subject_type: str | None = Query(default=None),
    subject_id: int | None = Query(default=None),
    product_line: str | None = Query(default=None),
    limit: int = Query(default=20),
    offset: int = Query(default=0),
):
    return _ok(
        _svc(request).list_reports(
            subject_type=subject_type,
            subject_id=subject_id,
            product_line=product_line,
            limit=limit,
            offset=offset,
        )
    )


@router.get("/{report_id}")
def get_report(report_id: int, request: Request):
    return _ok(_svc(request).get_report(report_id))
