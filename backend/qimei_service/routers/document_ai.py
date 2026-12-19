"""五大痛点：AI 个性化申请/文书（竞争力分析、项目策略、AI 文书草稿/发布/润色/审核、真实性核对）。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, require_non_guardian
from exceptions import ok
from services import document_ai_service

router = APIRouter(prefix="/doc-ai", tags=["document-ai"])


# ---------------- 竞争力分析 ----------------
@router.get("/competitiveness")
def list_analyses(
    student_id: int | None = None,
    application_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.list_analyses(db, user, student_id, application_id))


@router.post("/competitiveness")
def run_analysis(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.run_competitiveness_analysis(db, user, body))


@router.post("/competitiveness/{analysis_id}/confirm")
def confirm_analysis(
    analysis_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.confirm_analysis(db, user, analysis_id))


# ---------------- 文书策略 ----------------
@router.get("/strategies")
def list_strategies(
    student_id: int | None = None,
    application_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.list_strategies(db, user, student_id, application_id))


@router.post("/strategies")
def create_strategy(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.create_strategy(db, user, body))


@router.put("/strategies/{strategy_id}")
def update_strategy(
    strategy_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.update_strategy(db, user, strategy_id, body))


@router.post("/strategies/{strategy_id}/confirm")
def confirm_strategy(
    strategy_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.confirm_strategy(db, user, strategy_id))


# ---------------- AI 文书草稿 / 发布 / 润色 / 审核 ----------------
@router.get("/documents")
def list_documents(
    student_id: int | None = None,
    include_drafts: bool = True,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.list_ai_documents(db, user, student_id, include_drafts))


@router.post("/documents/generate")
def generate_document(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.generate_ai_document(db, user, body))


@router.post("/documents/{doc_id}/publish")
def publish_document(
    doc_id: int,
    body: dict = Body(default={}),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.publish_ai_document(db, user, doc_id, body))


@router.post("/documents/{doc_id}/polish")
def polish_document(
    doc_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.polish_document(db, user, doc_id, body))


@router.post("/documents/{doc_id}/review")
def review_document(
    doc_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.ai_review_document(db, user, doc_id))


# ---------------- 真实性声明与核对 ----------------
@router.get("/authenticity")
def list_authenticity(
    student_id: int | None = None,
    target_type: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.list_authenticity_checks(db, user, student_id, target_type))


@router.post("/authenticity/declare")
def declare_authenticity(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.submit_authenticity_declaration(db, user, body))


@router.post("/authenticity/{check_id}/ai-check")
def ai_check_authenticity(
    check_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.run_ai_consistency_check(db, user, check_id))


@router.post("/authenticity/{check_id}/resolve")
def resolve_authenticity(
    check_id: int,
    body: dict = Body(default={}),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(document_ai_service.resolve_authenticity_check(db, user, check_id, body))
