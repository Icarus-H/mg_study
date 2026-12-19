"""M1-05 人工复核与交互改判路由。

前缀：/api/zenan/profile/reviews
复核结论写入与规则修改走 M3-12 写操作网关：
  POST /api/zenan/write-ops/preview  action_id=profile.review.decide / profile.rule.update
  POST /api/zenan/write-ops/confirm
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.schemas.reviews import (
    ReviewConfigUpdateRequest,
    ReviewCreateRequest,
    ReviewSampleRequest,
    RuleEditDraftRequest,
)

router = APIRouter(prefix="/api/zenan/profile/reviews", tags=["profile-reviews"])


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


@router.get("/config")
def get_config(request: Request):
    """抽样复核配置（单行，id=1）。"""
    return _ok(request.app.state.profile_review_service.get_config())


@router.put("/config")
def update_config(req: ReviewConfigUpdateRequest, request: Request):
    """修改抽样复核配置（仅 admin/manager）。"""
    provided = req.model_fields_set
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role
    )
    service = request.app.state.profile_review_service
    data = service.update_config(
        operator_id=operator_id,
        operator_role=operator_role,
        enabled=req.enabled if "enabled" in provided else None,
        sample_rate=req.sample_rate if "sample_rate" in provided else None,
        product_line=req.product_line if "product_line" in provided else ...,
        sample_mode=req.sample_mode if "sample_mode" in provided else None,
        confidence_threshold=(
            req.confidence_threshold if "confidence_threshold" in provided else ...
        ),
    )
    return _ok(data)


@router.post("/sample/preview")
def preview_sample(req: ReviewSampleRequest, request: Request):
    """按抽样模式预览候选复核任务（不写库，供用户确认）。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role
    )
    service = request.app.state.profile_review_service
    data = service.preview_sample(
        operator_id=operator_id,
        operator_role=operator_role,
        limit=req.limit,
        sample_mode=req.sample_mode,
        sample_rate=req.sample_rate,
        product_line=req.product_line if "product_line" in req.model_fields_set else ...,
        confidence_threshold=(
            req.confidence_threshold
            if "confidence_threshold" in req.model_fields_set
            else ...
        ),
    )
    return _ok(data)


@router.post("/sample/apply")
def apply_sample(req: ReviewSampleRequest, request: Request):
    """确认后批量创建复核任务（pending）。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role
    )
    service = request.app.state.profile_review_service
    data = service.apply_sample(
        operator_id=operator_id,
        operator_role=operator_role,
        limit=req.limit,
        sample_mode=req.sample_mode,
        sample_rate=req.sample_rate,
        product_line=req.product_line if "product_line" in req.model_fields_set else ...,
        confidence_threshold=(
            req.confidence_threshold
            if "confidence_threshold" in req.model_fields_set
            else ...
        ),
    )
    return _ok(data)


@router.post("")
def create_review(req: ReviewCreateRequest, request: Request):
    """手动创建一个复核任务（当前评估结果快照写入 profile_review）。"""
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role
    )
    service = request.app.state.profile_review_service
    return _ok(
        service.create_manual_review(
            subject_type=req.subject_type,
            subject_id=req.subject_id,
            operator_id=operator_id,
            operator_role=operator_role,
            product_line=req.product_line,
        )
    )


@router.get("/misjudgments")
def list_misjudgments(
    request: Request,
    product_line: str | None = Query(default=None),
    rule_id: int | None = Query(default=None),
    review_decision: str | None = Query(default=None),
    created_after: str | None = Query(default=None),
    created_before: str | None = Query(default=None),
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """误判样本集：已复核且 is_misjudgment=true 的任务（含自动结果与改判结果）。"""
    service = request.app.state.profile_review_service
    return _ok(
        service.list_misjudgments(
            product_line=product_line,
            rule_id=rule_id,
            review_decision=review_decision,
            created_after=created_after,
            created_before=created_before,
            limit=limit,
            offset=offset,
        )
    )


@router.get("")
def list_reviews(
    request: Request,
    review_status: str | None = Query(default=None),
    review_decision: str | None = Query(default=None),
    product_line: str | None = Query(default=None),
    rule_id: int | None = Query(default=None),
    subject_type: str | None = Query(default=None),
    subject_id: int | None = Query(default=None),
    is_misjudgment: bool | None = Query(default=None),
    created_after: str | None = Query(default=None),
    created_before: str | None = Query(default=None),
    limit: int = Query(20, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """复核任务列表（支持按规则/产品线/结论/误判标记/日期过滤）。"""
    service = request.app.state.profile_review_service
    return _ok(
        service.list_reviews(
            review_status=review_status,
            review_decision=review_decision,
            product_line=product_line,
            rule_id=rule_id,
            subject_type=subject_type,
            subject_id=subject_id,
            is_misjudgment=is_misjudgment,
            created_after=created_after,
            created_before=created_before,
            limit=limit,
            offset=offset,
        )
    )


@router.get("/{review_id}")
def get_review(review_id: int, request: Request):
    """复核任务详情（含完整自动评估结果与改判结果）。"""
    return _ok(request.app.state.profile_review_service.get_review(review_id))


@router.post("/{review_id}/rule-edit/draft")
def draft_rule_edit(review_id: int, req: RuleEditDraftRequest, request: Request):
    """自然语言修改规则草案（不写库）。

    返回的 write_ops_preview_payload 可直接提交到通用写操作网关的 preview 接口：
    POST /api/zenan/write-ops/preview，action_id=profile.rule.update。
    """
    operator_id, operator_role = bind_identity(
        getattr(request.state, "actor", None), req.operator_id, req.operator_role
    )
    service = request.app.state.profile_review_service
    data = service.draft_rule_edit(
        review_id,
        instruction=req.instruction,
        operator_id=operator_id,
        operator_role=operator_role,
        proposed_rule_content=req.proposed_rule_content,
    )
    return _ok(data)
