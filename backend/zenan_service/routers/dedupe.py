"""M1-07 客户查重与归并路由。

查重只读（不写库）；合并走 M3-12 通用写操作网关：
``POST /api/zenan/write-ops/preview``（action_id=``crm.lead.merge``）
→ 用户确认 → ``POST /api/zenan/write-ops/confirm``。
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from backend.zenan_service.models import CustomerMergeLog
from backend.zenan_service.schemas.dedupe import DedupeBatchRequest, DedupeCheckRequest
from backend.zenan_service.services.lead_dedupe import (
    find_duplicates,
    find_duplicates_for_lead,
)

router = APIRouter(prefix="/api/zenan/dedupe", tags=["dedupe"])


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


def _session(request: Request):
    return request.app.state.db.session()


@router.post("/check")
def dedupe_check(req: DedupeCheckRequest, request: Request):
    """按姓名 + 手机号查重（只读）：返回候选与建议动作。"""
    session = _session(request)
    try:
        data = find_duplicates(
            session,
            req.customer_name,
            req.contact_info,
            exclude_lead_id=req.exclude_lead_id,
            limit=req.limit,
        )
    finally:
        session.close()
    return _ok(data)


@router.get("/leads/{lead_id}")
def dedupe_lead(lead_id: int, request: Request, limit: int = Query(default=20, ge=1, le=200)):
    """对已存在线索查重（排除自身）。"""
    session = _session(request)
    try:
        data = find_duplicates_for_lead(session, lead_id, limit=limit)
    finally:
        session.close()
    return _ok(data)


@router.post("/batch")
def dedupe_batch(req: DedupeBatchRequest, request: Request):
    """批量查重：输入多组姓名/联系方式，逐组返回候选。"""
    session = _session(request)
    try:
        results = []
        for index, item in enumerate(req.items):
            data = find_duplicates(
                session,
                item.customer_name,
                item.contact_info,
                exclude_lead_id=item.exclude_lead_id,
                limit=req.limit,
            )
            results.append({"index": index, "result": data})
    finally:
        session.close()
    return _ok({"total": len(results), "results": results})


@router.get("/merge-logs")
def dedupe_merge_logs(
    request: Request,
    source_id: int | None = Query(default=None),
    target_id: int | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """查询归并留痕（customer_merge_log）。"""
    session = _session(request)
    try:
        stmt = select(CustomerMergeLog)
        if source_id is not None:
            stmt = stmt.where(CustomerMergeLog.source_id == int(source_id))
        if target_id is not None:
            stmt = stmt.where(CustomerMergeLog.target_id == int(target_id))
        total = len(session.execute(stmt).scalars().all())
        rows = (
            session.execute(
                stmt.order_by(CustomerMergeLog.id.desc()).limit(int(limit)).offset(int(offset))
            )
            .scalars()
            .all()
        )
        items = [
            {
                "id": int(row.id),
                "entity_type": row.entity_type,
                "source_id": int(row.source_id),
                "target_id": int(row.target_id),
                "operator_id": int(row.operator_id) if row.operator_id else None,
                "request_id": row.request_id,
                "create_time": row.create_time.isoformat(timespec="seconds") if row.create_time else None,
            }
            for row in rows
        ]
    finally:
        session.close()
    return _ok({"total": total, "items": items, "limit": int(limit), "offset": int(offset)})
