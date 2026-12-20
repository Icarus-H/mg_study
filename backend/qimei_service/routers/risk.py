"""业务高危预警（退费/退单、退学、家庭破产/变故等）路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, require_staff, require_teacher
from exceptions import ok
from services import risk_service

router = APIRouter(prefix="/risk", tags=["risk"])


class FollowRequest(BaseModel):
    follow_record: str
    status: str = "following"
    is_false_positive: bool = False


class ManualAlertRequest(BaseModel):
    student_id: int
    risk_type: str = "other"
    trigger_reason: str
    evidence_message: str | None = None


@router.get("/business-alerts")
def business_alerts(
    status: str | None = None,
    risk_type: str | None = None,
    student_id: int | None = None,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = risk_service.list_business_alerts(
        db, user, status=status, risk_type=risk_type, student_id=student_id
    )
    return ok({"items": items, "total": len(items)})


@router.post("/business-alerts/{alert_id}/follow")
def follow_business_alert(
    alert_id: int,
    body: FollowRequest,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(
        risk_service.follow_business_alert(
            db,
            user,
            alert_id,
            follow_record=body.follow_record,
            status=body.status,
            is_false_positive=body.is_false_positive,
        )
    )


@router.post("/business-alerts/{alert_id}/false-positive")
def mark_business_false_positive(
    alert_id: int,
    body: FollowRequest | None = None,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    record = body.follow_record if body and body.follow_record else "经核实为误报，标记关闭"
    return ok(
        risk_service.follow_business_alert(
            db, user, alert_id, follow_record=record, status="dismissed", is_false_positive=True
        )
    )


@router.post("/business-alerts")
def create_manual_business_alert(
    body: ManualAlertRequest,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(
        risk_service.create_manual_business_alert(
            db,
            user,
            {
                "student_id": body.student_id,
                "risk_type": body.risk_type,
                "trigger_reason": body.trigger_reason,
                "evidence_message": body.evidence_message,
            },
        )
    )


@router.get("/summary")
def summary(user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    return ok(risk_service.risk_summary(db, user))
