"""学业考务（M4-04）路由。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from db import get_db
from deps import (
    AuthUser,
    require_non_guardian,
    require_own_student,
    require_student_user,
    require_teacher,
    resolve_student,
)
from exceptions import ApiError, ok
from services import academic_service

router = APIRouter(prefix="/academic", tags=["academic"])


class DeadlineCreate(BaseModel):
    student_id: int | None = None
    deadline_type: str = "other"
    title: str
    description: str | None = None
    deadline: str
    country: str | None = None
    exam_name: str | None = None
    reminder_enabled: bool = True
    reminder_days: list[int] | None = None


class DeadlineUpdate(BaseModel):
    deadline_type: str | None = None
    title: str | None = None
    description: str | None = None
    deadline: str | None = None
    country: str | None = None
    exam_name: str | None = None
    reminder_enabled: bool | None = None
    reminder_days: list[int] | None = None


class StatusUpdate(BaseModel):
    status: str


class ReminderSetting(BaseModel):
    enabled: bool = True
    remind_days: list[int] | None = None


@router.get("/deadlines")
def deadlines(
    student_id: int | None = None,
    include_done: bool = True,
    country: str | None = None,
    exam_name: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    items = academic_service.list_deadlines(
        db, user, student_id=student_id, include_done=include_done, country=country, exam_name=exam_name
    )
    return ok({"items": items, "total": len(items)})


@router.get("/deadlines/{deadline_id}")
def deadline_detail(
    deadline_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    d = academic_service.get_deadline(db, user, deadline_id)
    for_student_id = None
    if user.is_student:
        from models import StudentInfo

        s = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if s is not None:
            for_student_id = s.id
    return ok(academic_service.deadline_to_dict(db, d, for_student_id=for_student_id))


@router.get("/summary")
def summary(user: AuthUser = Depends(require_non_guardian), db: Session = Depends(get_db)):
    return ok(academic_service.upcoming_summary(db, user))


@router.post("/deadlines")
def create_deadline(
    body: DeadlineCreate,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(academic_service.create_deadline(db, user, body.model_dump()))


@router.put("/deadlines/{deadline_id}")
def update_deadline(
    deadline_id: int,
    body: DeadlineUpdate,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(
        academic_service.update_deadline(
            db, user, deadline_id, body.model_dump(exclude_unset=True)
        )
    )


@router.put("/deadlines/{deadline_id}/status")
def set_status(
    deadline_id: int,
    body: StatusUpdate,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(academic_service.set_deadline_status(db, user, deadline_id, body.status))


@router.put("/deadlines/{deadline_id}/settings")
def student_setting(
    deadline_id: int,
    body: ReminderSetting,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(
        academic_service.update_student_setting(
            db, student, deadline_id, enabled=body.enabled, remind_days=body.remind_days
        )
    )


@router.post("/reminders/scan")
def run_reminder_scan(
    user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)
):
    return ok(academic_service.scan_reminders(db))


@router.get("/scores")
def scores(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    student = resolve_student(db, user, student_id)
    return ok(academic_service.list_scores(db, student))


@router.get("/service-records")
def service_records(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    student = resolve_student(db, user, student_id)
    return ok(academic_service.list_service_records(db, student))


# ---------------- 学生自定义提醒 ----------------
class CustomReminderCreate(BaseModel):
    title: str
    remind_at: str
    repeat_rule: str = "once"
    timezone: str = "Asia/Shanghai"


@router.get("/custom-reminders")
def custom_reminders(
    student_id: int | None = None,
    include_done: bool = True,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    items = academic_service.list_custom_reminders(
        db, user, student_id=student_id, include_done=include_done
    )
    return ok({"items": items, "total": len(items)})


@router.post("/custom-reminders")
def create_custom_reminder(
    body: CustomReminderCreate,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    from services import schedule
    student = require_own_student(db, user)
    if body.timezone not in schedule.ZONES.values() or ":" not in body.remind_at:
        raise ApiError("请提供支持的时区和当地具体时刻", http_status=400)
    local = academic_service._parse_dt(body.remind_at, field="remind_at")
    try:
        when = schedule.storage(local, body.timezone)
    except (schedule.ZoneInfoNotFoundError, OverflowError):
        when = None
    if when is None:
        raise ApiError("时区数据缺失，或当地夏令时切换导致时刻无效或重复，请更换时间", http_status=400)
    return ok(
        academic_service.create_custom_reminder(
            db,
            student,
            title=body.title,
            remind_at=when,
            repeat_rule=body.repeat_rule, timezone=body.timezone,
        )
    )


@router.post("/custom-reminders/{reminder_id}/cancel")
def cancel_custom_reminder(
    reminder_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(academic_service.cancel_custom_reminder(db, user, reminder_id))


@router.post("/reminders/scan-all")
def run_all_reminder_scan(user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    return ok(
        {
            "deadline": academic_service.scan_reminders(db),
            "custom": academic_service.scan_custom_reminders(db),
        }
    )


# ---------------- 考试/考务申请 ----------------
class ExamApplicationCreate(BaseModel):
    student_id: int | None = None
    country: str
    exam_name: str
    exam_date: str | None = None
    exam_location: str | None = None
    notes: str | None = None
    exam_type: str | None = None


class ExamApplicationStatusUpdate(BaseModel):
    status: str
    notes: str | None = None


@router.get("/exam-applications")
def exam_applications(
    student_id: int | None = None,
    status: str | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(
        academic_service.list_exam_applications(db, user, student_id=student_id, status=status)
    )


@router.post("/exam-applications")
def create_exam_application(
    body: ExamApplicationCreate,
    user: AuthUser = Depends(require_student_user),
    db: Session = Depends(get_db),
):
    student = require_own_student(db, user)
    return ok(
        academic_service.create_exam_application(
            db,
            student,
            country=body.country,
            exam_name=body.exam_name,
            exam_date=body.exam_date,
            exam_location=body.exam_location,
            notes=body.notes,
            exam_type=body.exam_type,
        )
    )


@router.post("/exam-applications/{application_id}/cancel")
def cancel_exam(application_id: int, user: AuthUser = Depends(require_student_user), db: Session = Depends(get_db)):
    return ok(academic_service.change_exam(db, user, application_id, None))


@router.post("/exam-applications/{application_id}/reschedule")
def reschedule_exam(application_id: int, exam_date: str, user: AuthUser = Depends(require_student_user),
                    db: Session = Depends(get_db)):
    return ok(academic_service.change_exam(db, user, application_id, exam_date))


@router.put("/exam-applications/{application_id}/status")
def update_exam_application_status(
    application_id: int,
    body: ExamApplicationStatusUpdate,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(
        academic_service.update_exam_application_status(
            db, user, application_id, status=body.status, notes=body.notes
        )
    )
