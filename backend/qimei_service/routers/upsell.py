"""增值转化与老带新推荐（M4-07）路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from db import get_db
from deps import (
    AuthUser,
    require_non_guardian,
    require_own_student,
    require_staff,
    require_student_user,
    require_upsell_staff,
)
from exceptions import ok
from services import upsell_service

router = APIRouter(prefix="/upsell", tags=["upsell"])


class ConsentRequest(BaseModel):
    consent: bool
    contact_preference: str | None = None


class LeadRequest(BaseModel):
    interest_type: str | None = None
    intended_country: str | None = None
    note: str | None = None
    student_id: int | None = None


class ReferralCreateRequest(BaseModel):
    referrer_student_id: int | None = None
    referee_name: str | None = None
    referee_contact: str | None = None
    referee_student_id: int | None = None
    referrer_discount_percent: float | None = None
    referee_discount_percent: float | None = None
    note: str | None = None


class ReferralStatusRequest(BaseModel):
    status: str
    referee_student_id: int | None = None


@router.get("/referral-program")
def referral_program(user: AuthUser = Depends(require_non_guardian)):
    return ok(upsell_service.referral_program())


@router.get("/consent")
def get_consent(user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    student = require_own_student(db, user)
    return ok(upsell_service.consent_to_dict(db, student))


@router.put("/consent")
def set_consent(
    body: ConsentRequest,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(
        upsell_service.set_consent(
            db, user, student, consent=body.consent, contact_preference=body.contact_preference
        )
    )


@router.get("/recommendations")
def recommendations(
    limit: int = 3, current_degree: str | None = None, target_degree: str | None = None,
    stage: str | None = None, country: str | None = None,
    ielts: float | None = None, intake: str | None = None, major: str | None = None,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(upsell_service.recommend_projects(db,student,limit=limit,current_degree=current_degree,
             target_degree=target_degree,stage=stage,country=country,ielts=ielts,intake=intake,major=major))


@router.post("/leads")
def create_lead(
    body: LeadRequest,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(
        upsell_service.create_lead(
            db,
            user,
            student,
            interest_type=body.interest_type,
            intended_country=body.intended_country,
            note=body.note,
            source="page",
        )
    )


@router.get("/leads")
def list_leads(
    student_id: int | None = None,
    status: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    items = upsell_service.list_leads(db, user, student_id=student_id, status=status)
    return ok(
        {
            "items": items,
            "total": len(items),
            "status_labels": upsell_service.LEAD_STATUS_LABELS,
        }
    )


@router.post("/leads/{lead_id}/push")
def push_lead(
    lead_id: int,
    user: AuthUser = Depends(require_upsell_staff),
    db: Session = Depends(get_db),
):
    return ok(upsell_service.manual_push_lead(db, user, lead_id))


@router.get("/referrals")
def list_referrals(
    status: str | None = None,
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    items = upsell_service.list_referrals(db, user, status=status, student_id=student_id)
    return ok(
        {
            "items": items,
            "total": len(items),
            "status_labels": upsell_service.REFERRAL_STATUS_LABELS,
            "program": upsell_service.referral_program(),
        }
    )


@router.post("/referrals/respond")
def respond_referral(body: dict, user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    return ok(upsell_service.respond_referral(db,user,body.get("code"),body.get("consent")))


@router.post("/referrals")
def create_referral(
    body: ReferralCreateRequest,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(upsell_service.create_referral(db, user, body.model_dump()))


@router.get("/students")
def upsell_students(
    user: AuthUser = Depends(require_upsell_staff),
    db: Session = Depends(get_db),
):
    """增值/线索场景下工作人员可选的学生列表（仅 id/姓名/学校等基本信息）。"""
    from sqlalchemy import select

    from models import StudentInfo, SysUser

    rows = db.execute(
        select(StudentInfo, SysUser.real_name)
        .join(SysUser, SysUser.id == StudentInfo.user_id)
        .order_by(StudentInfo.id)
    ).all()
    return ok(
        {
            "items": [
                {
                    "id": s.id,
                    "name": name,
                    "school": s.school,
                    "major": s.major,
                    "abroad_country": s.abroad_country,
                }
                for s, name in rows
            ]
        }
    )


@router.put("/referrals/{referral_id}/status")
def update_referral_status(
    referral_id: int,
    body: ReferralStatusRequest,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(
        upsell_service.update_referral_status(
            db, user, referral_id, body.model_dump(exclude_unset=True)
        )
    )
