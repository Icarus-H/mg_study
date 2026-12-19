"""M1-10 批量任务路由。

- 大批量 Excel / PDF 异步处理：建任务后台跑，`GET /jobs/{job_id}` 轮询进度；
- 单条失败隔离 + 重试 + 失败清单下载（Excel）；
- 所有接口沿用统一返回 `{"code":0,"message":"ok","data":...}`。
"""
from __future__ import annotations

import io
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.schemas.batch import BatchJobCreateRequest, BatchRetryRequest
from backend.zenan_service.services.batch_service import BatchService

router = APIRouter(prefix="/api/zenan/batch", tags=["batch"])


def _svc(request: Request) -> BatchService:
    return request.app.state.batch_service


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


@router.post("/jobs")
def create_job(req: BatchJobCreateRequest, request: Request):
    """按条目 JSON 创建批量任务（extract_source / evaluate_subject / generate_report）。"""
    created_by, created_role = bind_identity(
        getattr(request.state, "actor", None), req.created_by, req.created_role
    )
    data = _svc(request).create_job(
        req.job_type,
        req.items,
        created_by=created_by,
        created_role=created_role,
        params=req.params,
        run_async=req.run_async,
    )
    return _ok(data)


@router.post("/jobs/excel")
async def create_excel_job(
    request: Request,
    file: UploadFile = File(...),
    run_async: bool = Form(default=True),
    created_by: int | None = Form(default=None),
    created_role: str | None = Form(default=None),
):
    """上传 Excel/CSV：每一行作为一条抽取任务（异步处理）。"""
    content = await file.read()
    created_by, created_role = bind_identity(
        getattr(request.state, "actor", None), created_by, created_role
    )
    data = _svc(request).create_extract_job_from_excel(
        content,
        file.filename,
        created_by=created_by,
        created_role=created_role,
        run_async=run_async,
    )
    return _ok(data)


@router.post("/jobs/files")
async def create_files_job(
    request: Request,
    files: list[UploadFile] = File(...),
    run_async: bool = Form(default=True),
    created_by: int | None = Form(default=None),
    created_role: str | None = Form(default=None),
):
    """上传多个 PDF/文档：每个文件作为一条抽取任务（异步处理）。"""
    created_by, created_role = bind_identity(
        getattr(request.state, "actor", None), created_by, created_role
    )
    loaded: list[tuple[str, bytes]] = []
    for upload in files:
        loaded.append((upload.filename or "file", await upload.read()))
    data = _svc(request).create_extract_job_from_files(
        loaded,
        created_by=created_by,
        created_role=created_role,
        run_async=run_async,
    )
    return _ok(data)


@router.get("/jobs")
def list_jobs(
    request: Request,
    status: str | None = Query(default=None),
    job_type: str | None = Query(default=None),
    limit: int = Query(default=20),
    offset: int = Query(default=0),
):
    return _ok(_svc(request).list_jobs(status=status, job_type=job_type, limit=limit, offset=offset))


@router.get("/jobs/{job_id}")
def get_job(
    job_id: int,
    request: Request,
    include_items: bool = Query(default=True),
):
    """轮询任务进度与条目状态。"""
    return _ok(_svc(request).get_job(job_id, include_items=include_items))


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: int, req: BatchRetryRequest, request: Request):
    """只重跑失败条目（可指定 item_ids），attempts 留痕。"""
    data = _svc(request).retry_job(job_id, item_ids=req.item_ids, run_async=req.run_async)
    return _ok(data)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: int, request: Request):
    """取消未结束的批量任务。"""
    return _ok(_svc(request).cancel_job(job_id))


@router.get("/jobs/{job_id}/failed-items")
def failed_items(job_id: int, request: Request):
    """查看失败条目（输入摘要已脱敏）。"""
    return _ok(_svc(request).failed_items(job_id))


@router.get("/jobs/{job_id}/failures/export")
def export_failed_items(job_id: int, request: Request):
    """下载失败清单 Excel。"""
    content, filename, row_count = _svc(request).export_failed_excel(job_id)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "X-Batch-Failed-Count": str(row_count),
    }
    return StreamingResponse(
        io.BytesIO(content),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )
