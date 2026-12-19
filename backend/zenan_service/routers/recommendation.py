"""M1-04 产品匹配与细分专业推荐路由。"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.zenan_service.errors import ValidationFailed
from backend.zenan_service.schemas.recommendation import RecommendRequest

router = APIRouter(prefix="/api/zenan/recommendation", tags=["recommendation"])


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


@router.get("/catalog")
def catalog(request: Request, product_line: str | None = Query(default=None)):
    """产品目录：不传 product_line 为产品线列表摘要，传则返回该产品线详情。"""
    service = request.app.state.recommendation_service
    return _ok(service.catalog(product_line))


@router.get("/catalog/{product_line}")
def catalog_detail(product_line: str, request: Request):
    service = request.app.state.recommendation_service
    return _ok(service.catalog(product_line))


@router.post("/recommend")
def recommend(req: RecommendRequest, request: Request):
    """动态计算 Top-N 产品/通道/细分专业推荐（不写结果表，可按需记录评估快照）。"""
    service = request.app.state.recommendation_service
    try:
        data = service.recommend(
            subject_type=req.subject_type,
            subject_id=req.subject_id,
            fields=req.fields,
            evidence=req.evidence,
            llm_dimensions=req.llm_dimensions,
            source_type=req.source_type,
            stage=req.stage,
            product_lines=req.product_lines,
            top_n=req.top_n,
            view=req.view,
            include_not_matched=req.include_not_matched,
            include_details=req.include_details,
            record_snapshot=req.record_snapshot,
        )
    except ValueError as exc:
        raise ValidationFailed(str(exc)) from exc
    return _ok(data)
