"""业务高危预警（退费/退单、退学、家庭破产/变故等）与高危总览。"""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from clients import audit_write_or_raise
from deps import AuthUser, can_access_student
from exceptions import ApiError
from services import refund_service
from models import (
    StudentHighRiskAlert,
    StudentInfo,
    StudentPsychAlert,
    StudentPsychProfile,
    SysUser,
)
from services.psych_service import (
    BUSINESS_RISK_RULES,
    RISK_LABELS,
    accessible_students,
    list_psych_alerts,
    notify_teacher_of_high_risk,
)
from utils import now

BUSINESS_RISK_TYPE_LABELS = {
    "refund": "退费/退单",
    "dropout": "退学/辍学",
    "family_bankruptcy": "家庭重大变故/经济困难",
    "other": "其他",
}


def business_alert_to_dict(db: Session, a: StudentHighRiskAlert) -> dict[str, Any]:
    student = db.get(StudentInfo, a.student_id)
    user = db.get(SysUser, student.user_id) if student else None
    return {
        "id": a.id,
        "student_id": a.student_id,
        "student_name": user.real_name if user else "",
        "risk_type": a.risk_type,
        "risk_type_label": BUSINESS_RISK_TYPE_LABELS.get(a.risk_type, a.risk_type),
        "risk_level": a.risk_level,
        "risk_label": RISK_LABELS.get(a.risk_level, a.risk_level),
        "trigger_reason": a.trigger_reason,
        "evidence_message": a.evidence_message,
        "status": a.status,
        "is_false_positive": bool(a.is_false_positive),
        "teacher_id": a.teacher_id,
        "follow_record": a.follow_record,
        "notified": bool(a.notified),
        "source": a.source,
        "resolved_time": a.resolved_time.isoformat(sep=" ") if a.resolved_time else None,
        "create_time": a.create_time.isoformat(sep=" ") if a.create_time else None,
        "update_time": a.update_time.isoformat(sep=" ") if a.update_time else None,
    }


def list_business_alerts(
    db: Session,
    user: AuthUser,
    *,
    status: str | None = None,
    risk_type: str | None = None,
    student_id: int | None = None,
) -> list[dict[str, Any]]:
    stmt = select(StudentHighRiskAlert).order_by(StudentHighRiskAlert.id.desc())
    if status:
        stmt = stmt.where(StudentHighRiskAlert.status == status)
    if risk_type:
        stmt = stmt.where(StudentHighRiskAlert.risk_type == risk_type)
    if student_id:
        stmt = stmt.where(StudentHighRiskAlert.student_id == student_id)
    allowed = {s.id for s in accessible_students(db, user)}
    return [business_alert_to_dict(db, a) for a in db.scalars(stmt).all() if a.student_id in allowed]


def follow_business_alert(
    db: Session,
    user: AuthUser,
    alert_id: int,
    *,
    follow_record: str,
    status: str,
    is_false_positive: bool = False,
) -> dict[str, Any]:
    alert = db.scalar(select(StudentHighRiskAlert).where(StudentHighRiskAlert.id == alert_id)
                      .with_for_update().execution_options(populate_existing=True))
    if alert is None:
        raise ApiError("业务高危预警不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, alert.student_id)
    if not user.is_staff or student is None or not can_access_student(db, user, student):
        raise ApiError("无权跟进该学生预警", code=4001, http_status=403)
    if status not in ("following", "resolved", "dismissed"):
        raise ApiError("status 只能为 following/resolved/dismissed", code=4001, http_status=400)
    if is_false_positive:
        status = "dismissed"
    closing = None
    if alert.risk_type == "refund" and alert.source == "chat":
        closing = refund_service.validate_follow(db, user, alert, status, follow_record)
    elif not user.is_teacher:
        raise ApiError("无权跟进该学生预警", code=4001, http_status=403)
    audit_write_or_raise(
        user.id,
        "student_high_risk_alert",
        "StudentHighRiskAlert",
        {"alert_id": alert_id, "status": status, "follow_record": follow_record, "is_false_positive": is_false_positive},
    )
    if closing is not None:
        closing.status, closing.closed_at = "closed", now()
    alert.status = status
    alert.follow_record = follow_record
    alert.is_false_positive = 1 if is_false_positive else 0
    alert.teacher_id = alert.teacher_id or user.id
    if status in ("resolved", "dismissed"):
        alert.resolved_time = now()
        remaining = db.scalar(
            select(func.count()).select_from(StudentHighRiskAlert).where(
                StudentHighRiskAlert.student_id == alert.student_id,
                StudentHighRiskAlert.status.in_(("pending", "following")),
            )
        ) or 0
        psych_remaining = db.scalar(
            select(func.count()).select_from(StudentPsychAlert).where(
                StudentPsychAlert.student_id == alert.student_id,
                StudentPsychAlert.status.in_(("pending", "following")),
            )
        ) or 0
        if remaining == 0 and psych_remaining == 0 and not is_false_positive:
            profile = db.scalar(
                select(StudentPsychProfile).where(StudentPsychProfile.student_id == alert.student_id)
            )
            if profile is not None:
                profile.risk_level = "low"
                db.add(profile)
    db.add(alert)
    db.commit()
    db.refresh(alert)
    return business_alert_to_dict(db, alert)


def create_manual_business_alert(db: Session, user: AuthUser, data: dict[str, Any]) -> dict[str, Any]:
    student_id = data.get("student_id")
    if student_id is None:
        raise ApiError("缺少 student_id", code=4001, http_status=400)
    student = db.get(StudentInfo, int(student_id))
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    if not can_access_student(db, user, student):
        raise ApiError("无权为该学生创建预警", code=4001, http_status=403)
    risk_type = data.get("risk_type", "other")
    if risk_type not in BUSINESS_RISK_TYPE_LABELS:
        raise ApiError("risk_type 不合法", code=4001, http_status=400)
    reason = (data.get("trigger_reason") or "").strip()
    if not reason:
        raise ApiError("trigger_reason 不能为空", code=4001, http_status=400)
    audit_write_or_raise(
        user.id,
        "student_high_risk_alert",
        "StudentHighRiskAlert",
        {"student_id": student.id, "risk_type": risk_type, "reason": reason},
    )
    alert = StudentHighRiskAlert(
        student_id=student.id,
        risk_type=risk_type,
        risk_level="high",
        trigger_reason=reason,
        evidence_message=data.get("evidence_message"),
        status="pending",
        teacher_id=student.class_teacher_id or user.id,
        source="manual",
    )
    db.add(alert)
    db.flush()
    notif = notify_teacher_of_high_risk(
        db,
        student,
        [reason],
        related_id=alert.id,
    )
    alert.notified = 1 if notif.get("send_status") == "sent" else 0
    db.add(alert)
    db.commit()
    db.refresh(alert)
    out = business_alert_to_dict(db, alert)
    out["notification"] = notif
    return out


def risk_summary(db: Session, user: AuthUser) -> dict[str, Any]:
    psych = list_psych_alerts(db, user)
    business = list_business_alerts(db, user)
    allowed_ids = {s.id for s in accessible_students(db, user)}

    def count(items: list[dict[str, Any]], key: str, value: str) -> int:
        return sum(1 for i in items if i.get(key) == value)

    by_type: dict[str, int] = {}
    for a in business:
        by_type[a["risk_type"]] = by_type.get(a["risk_type"], 0) + 1
    return {
        "psych": {
            "total": len(psych),
            "pending": count(psych, "status", "pending"),
            "following": count(psych, "status", "following"),
            "resolved": count(psych, "status", "resolved"),
            "dismissed": count(psych, "status", "dismissed"),
            "high": count(psych, "risk_level", "high"),
        },
        "business": {
            "total": len(business),
            "pending": count(business, "status", "pending"),
            "following": count(business, "status", "following"),
            "resolved": count(business, "status", "resolved"),
            "dismissed": count(business, "status", "dismissed"),
            "by_type": by_type,
        },
        "students_monitored": len(allowed_ids),
        "pending_total": count(psych, "status", "pending") + count(business, "status", "pending"),
    }
