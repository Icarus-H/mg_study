"""进度追踪（M4-05）路由：进度、时间轴事件、SLA 预警、文书版本确认、顾问交接。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, get_current_user, require_staff, require_staff_or_guardian
from exceptions import ok
from services import progress_service

router = APIRouter(prefix="/progress", tags=["progress"])


class ProgressCreate(BaseModel):
    student_id: int
    target_school: str
    target_major: str | None = None
    stage: str = "document_prep"
    progress_detail: str | None = None
    deadline: str | None = None
    next_action: str | None = None
    handler_id: int | None = None
    sla_days: int | None = None
    evidence: list | None = None


class ProgressUpdate(BaseModel):
    target_school: str | None = None
    target_major: str | None = None
    stage: str | None = None
    progress_detail: str | None = None
    deadline: str | None = None
    next_action: str | None = None
    handler_id: int | None = None
    sla_days: int | None = None
    evidence: list | None = None
    event_title: str | None = None
    event_detail: str | None = None


@router.get("")
def list_progress(
    student_id: int | None = None,
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return ok(progress_service.list_progress(db, user, student_id=student_id))


@router.post("")
def create_progress(
    body: ProgressCreate,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.create_progress(db, user, body.model_dump()))


@router.put("/{progress_id}")
def update_progress(
    progress_id: int,
    body: ProgressUpdate,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(
        progress_service.update_progress(
            db, user, progress_id, body.model_dump(exclude_unset=True)
        )
    )


# ---------------- 时间轴事件 ----------------
@router.post("/{progress_id}/events")
def add_progress_event(
    progress_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.add_progress_event(db, user, progress_id, body))


# ---------------- SLA 超时预警 ----------------
@router.get("/sla-alerts")
def list_sla_alerts(
    level: str | None = None,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.list_sla_alerts(db, user, level=level))


@router.post("/sla-alerts/scan")
def scan_sla_alerts(
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.scan_progress_sla(db))


# ---------------- 文书版本库与确认 ----------------
@router.get("/documents")
def list_documents(
    student_id: int | None = None,
    status: str | None = None,
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return ok(
        progress_service.list_documents(
            db, user, student_id=student_id, status=status
        )
    )


@router.post("/documents")
def create_document(
    body: dict = Body(...),
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.create_document(db, user, body))


@router.post("/documents/{doc_id}/confirm")
def confirm_document(
    doc_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return ok(
        progress_service.confirm_document(
            db,
            user,
            doc_id,
            action=str(body.get("action") or "confirm"),
            comment=body.get("comment"),
        )
    )


# ---------------- 顾问数字交接包 ----------------
@router.get("/handovers")
def list_handovers(
    status: str | None = None,
    student_id: int | None = None,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(
        progress_service.list_consultant_handovers(
            db, user, status=status, student_id=student_id
        )
    )


@router.post("/handovers")
def create_handover(
    body: dict = Body(...),
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.create_consultant_handover(db, user, body))


@router.post("/handovers/{handover_id}/accept")
def accept_handover(
    handover_id: int,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.accept_consultant_handover(db, user, handover_id))


@router.post("/handovers/{handover_id}/cancel")
def cancel_handover(
    handover_id: int,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(progress_service.cancel_consultant_handover(db, user, handover_id))
