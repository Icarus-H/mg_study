"""心理关怀与学生端情绪对话路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from db import get_db
from deps import (
    AuthUser,
    can_access_student,
    require_own_student,
    require_student_user,
    require_teacher,
)
from exceptions import ApiError, ok
from models import (
    StudentInfo,
    StudentPsychAlert,
    StudentPsychProfile,
    StudentPsychRecord,
    SysUser,
)
from services import chat_service, psych_service
from services.psych_service import RISK_LABELS

router = APIRouter(prefix="/psych", tags=["psych"])


class PsychChatRequest(BaseModel):
    content: str
    session_id: int | None = None
    language: str | None = None


@router.post("/chat")
def psych_chat(
    body: PsychChatRequest,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    return ok(
        chat_service.handle_chat(
            db,
            user,
            content=body.content,
            session_id=body.session_id,
            language=body.language,
        )
    )


class FollowRequest(BaseModel):
    follow_record: str
    status: str = "following"
    is_false_positive: bool = False


@router.get("/me/overview")
def my_overview(user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    student = require_own_student(db, user)
    return ok(psych_service.student_psych_overview(db, student.id))


@router.get("/students")
def students(user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    return ok({"items": psych_service.student_overviews(db, user)})


@router.get("/students/{student_id}/overview")
def student_detail(
    student_id: int,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    student = db.get(StudentInfo, student_id)
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    if not can_access_student(db, user, student):
        raise ApiError("无权访问该学生数据", code=4001, http_status=403)
    user_row = db.get(SysUser, student.user_id)
    profile = db.scalar(select(StudentPsychProfile).where(StudentPsychProfile.student_id == student.id))
    records = db.scalars(
        select(StudentPsychRecord)
        .where(StudentPsychRecord.student_id == student.id)
        .order_by(StudentPsychRecord.id.desc())
        .limit(20)
    ).all()
    alerts = db.scalars(
        select(StudentPsychAlert)
        .where(StudentPsychAlert.student_id == student.id)
        .order_by(StudentPsychAlert.id.desc())
    ).all()
    return ok(
        {
            "student": {
                "id": student.id,
                "name": user_row.real_name if user_row else "",
                "school": student.school,
                "major": student.major,
                "abroad_country": student.abroad_country,
                "class_teacher_id": student.class_teacher_id,
            },
            "profile": {
                "latest_emotion_tag": profile.latest_emotion_tag if profile else None,
                "emotion_score": profile.emotion_score if profile else None,
                "risk_level": profile.risk_level if profile else "low",
                "risk_label": RISK_LABELS.get(profile.risk_level if profile else "low"),
                "last_interaction_time": profile.last_interaction_time.isoformat(sep=" ")
                if profile and profile.last_interaction_time
                else None,
                "weekly_summary": profile.weekly_summary if profile else None,
            },
            "records": [
                {
                    "id": r.id,
                    "emotion_tag": r.emotion_tag,
                    "emotion_score": r.emotion_score,
                    "interaction_content": r.interaction_content,
                    "trigger_keywords": r.trigger_keywords,
                    "record_date": r.record_date.isoformat() if r.record_date else None,
                    "create_time": r.create_time.isoformat(sep=" ") if r.create_time else None,
                }
                for r in records
            ],
            "alerts": [psych_service.alert_to_dict(db, a) for a in alerts],
        }
    )


@router.get("/alerts")
def alerts(
    status: str | None = None,
    risk_level: str | None = None,
    student_id: int | None = None,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = psych_service.list_psych_alerts(
        db, user, status=status, risk_level=risk_level, student_id=student_id
    )
    return ok({"items": items, "total": len(items)})


@router.post("/alerts/{alert_id}/follow")
def follow(
    alert_id: int,
    body: FollowRequest,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    result = psych_service.follow_psych_alert(
        db,
        user,
        alert_id,
        follow_record=body.follow_record,
        status=body.status,
        is_false_positive=body.is_false_positive,
    )
    return ok(result)


@router.post("/alerts/{alert_id}/false-positive")
def mark_false_positive(
    alert_id: int,
    body: FollowRequest | None = None,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    record = body.follow_record if body and body.follow_record else "经核实为误报，标记关闭"
    result = psych_service.follow_psych_alert(
        db, user, alert_id, follow_record=record, status="dismissed", is_false_positive=True
    )
    return ok(result)


@router.get("/statistics")
def statistics(user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    return ok(psych_service.psych_statistics(db, user))

@router.get("/care-preferences")
def care_preferences(user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    from services.care_preferences import read
    return ok(read(db,require_own_student(db,user).id))


@router.put("/care-preferences")
def update_care_preferences(body: dict, user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    from services.care_preferences import save
    return ok(save(db,require_own_student(db,user),body))
