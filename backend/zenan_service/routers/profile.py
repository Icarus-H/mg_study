"""M1-03 用户画像规则引擎路由：维度目录 / 维度预览 / 规则校验 / 规则查询 / 画像评估。"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.zenan_service.errors import NotFoundError, ValidationFailed
from backend.zenan_service.schemas.profile import (
    DimensionJudgeRequest,
    DimensionPreviewRequest,
    ProfileEvaluateRequest,
    RuleValidateRequest,
)
from backend.zenan_service.services.profile_dimensions import (
    DIMENSION_CATALOG_VERSION,
    DIMENSION_KEYS,
    FIELD_CATALOG_VERSION,
    PRIOR_VERSION,
    SOURCE_PRIORS,
    dimensions_catalog,
)
from backend.zenan_service.services.profile_engine import (
    compute_field_states,
    derive_dimensions,
    evaluate_profile,
)
from backend.zenan_service.services.profile_rule_service import validate_rule_payload

router = APIRouter(prefix="/api/zenan/profile", tags=["profile"])


def _ok(data):
    return {"code": 0, "message": "ok", "data": data}


@router.get("/dimensions")
def get_dimensions():
    """维度目录 + 渠道先验 + 易变性配置（给前端/规则作者）。"""
    return _ok(dimensions_catalog())


@router.post("/dimensions/preview")
def preview_dimensions(req: DimensionPreviewRequest):
    """输入 fields/evidence，返回各维度分与来源（调试用，不落库）。"""
    if req.source_type not in SOURCE_PRIORS:
        raise ValidationFailed(f"未知 source_type：{req.source_type}")
    field_result = compute_field_states(req.fields, req.evidence, source_type=req.source_type)
    dimensions = derive_dimensions(
        field_result["fields"], req.llm_dimensions, warnings=field_result["warnings"]
    )
    return _ok({
        "source_type": req.source_type,
        "portrait_confidence": field_result["portrait_confidence"],
        "catalog_version": DIMENSION_CATALOG_VERSION,
        "field_catalog_version": FIELD_CATALOG_VERSION,
        "prior_version": PRIOR_VERSION,
        "fields": field_result["fields"],
        "dimensions": [dimensions[key] for key in DIMENSION_KEYS],
        "warnings": field_result["warnings"],
    })


@router.post("/dimensions/judge")
def judge_dimensions(req: DimensionJudgeRequest, request: Request):
    """M1-03 维度 LLM 判断（EX-09）：返回 LLM 维度分 + 与规则派生合并后的维度。"""
    if req.source_type not in SOURCE_PRIORS:
        raise ValidationFailed(f"未知 source_type：{req.source_type}")
    client = getattr(request.app.state, "profile_dimension_client", None)
    if client is None:
        raise ValidationFailed("画像维度判断客户端未初始化")
    result = client.judge(
        fields=req.fields,
        evidence=req.evidence,
        operator_id=req.operator_id,
    )
    llm_dimensions = result.dimensions if result.ok else {}
    field_result = compute_field_states(req.fields, req.evidence, source_type=req.source_type)
    dimensions = derive_dimensions(
        field_result["fields"], llm_dimensions, warnings=field_result["warnings"]
    )
    return _ok({
        "mode": result.mode if result.ok else "template",
        "ok": bool(result.ok),
        "model": result.model,
        "error": result.error,
        "error_message": result.error_message,
        "latency_ms": result.latency_ms,
        "llm_dimensions": llm_dimensions,
        "dimensions": [dimensions[key] for key in DIMENSION_KEYS],
        "warnings": field_result["warnings"],
    })


@router.post("/engine/evaluate")
def evaluate(req: ProfileEvaluateRequest, request: Request):
    """按启用规则评估每种产品：四态 + 适配分 + 维度解释 + 下一步问题。"""
    if req.subject_type or req.subject_id is not None:
        if not req.subject_type or req.subject_id is None:
            raise ValidationFailed("subject_type 与 subject_id 必须成对提供")
        evidence_service = request.app.state.profile_evidence_service
        try:
            result = evidence_service.evaluate_subject(
                req.subject_type,
                req.subject_id,
                stage=req.stage,
                product_lines=req.product_lines,
                llm_dimensions=req.llm_dimensions,
                extra_fields=req.fields or None,
                extra_evidence=req.evidence or None,
                record_snapshot=req.record_snapshot,
            )
        except ValueError as exc:
            raise ValidationFailed(str(exc)) from exc
        return _ok(result)
    service = request.app.state.profile_rule_service
    rules = service.enabled_rules()
    try:
        result = evaluate_profile(
            fields=req.fields,
            evidence=req.evidence,
            llm_dimensions=req.llm_dimensions,
            source_type=req.source_type,
            stage=req.stage or "potential",
            rules=rules,
            product_lines=req.product_lines,
        )
    except ValueError as exc:
        raise ValidationFailed(str(exc)) from exc
    return _ok(result)


@router.post("/rules/validate")
def validate_rule(req: RuleValidateRequest):
    """校验一份规则 JSON（不写库）。"""
    return _ok(
        validate_rule_payload(
            req.rule_content,
            product_line=req.product_line,
            rule_name=req.rule_name,
            priority=req.priority,
        )
    )


@router.get("/rules")
def list_rules(
    request: Request,
    status: int | None = Query(default=None, ge=0, le=1),
    product_line: str | None = Query(default=None),
):
    """规则列表：支持按启用状态、产品线过滤。"""
    service = request.app.state.profile_rule_service
    items = service.list_rules(status=status, product_line=product_line)
    return _ok({"total": len(items), "items": items})


@router.get("/rules/{rule_id}")
def get_rule(rule_id: int, request: Request):
    """规则详情。"""
    service = request.app.state.profile_rule_service
    rule = service.get_rule(rule_id)
    if rule is None:
        raise NotFoundError(f"规则不存在：{rule_id}")
    return _ok(rule)


@router.get("/engine/evidence")
def list_evidence(
    request: Request,
    subject_type: str = Query(...),
    subject_id: int = Query(...),
    include_inactive: bool = Query(False),
):
    """证据账本查询：默认只返回 active，include_inactive=true 含 superseded/merged。"""
    service = request.app.state.profile_evidence_service
    return _ok(
        service.list_evidence(
            subject_type, subject_id, include_inactive=include_inactive
        )
    )


@router.get("/engine/snapshots")
def list_snapshots(
    request: Request,
    subject_type: str = Query(...),
    subject_id: int = Query(...),
    limit: int = Query(20, ge=1, le=100),
):
    """评估快照列表（倒序）。"""
    service = request.app.state.profile_evidence_service
    return _ok(service.list_snapshots(subject_type, subject_id, limit=limit))


@router.get("/engine/candidates")
def merge_candidates(
    request: Request,
    potential_id: int = Query(...),
):
    """潜在画像按联系方式匹配到的正式画像候选（只读）。"""
    service = request.app.state.profile_evidence_service
    return _ok(service.merge_candidates(potential_id=potential_id))
