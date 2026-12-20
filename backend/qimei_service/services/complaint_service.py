"""学生助手投诉/反馈登记：M4-03 摘要分类、落库、通知与学生端回复。"""
from __future__ import annotations

import logging

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from clients import notify_send
from deps import AuthUser
from exceptions import ApiError
from models import (
    ApplicationProgress,
    StudentComplaint,
    StudentInfo,
    StudentTeamMember,
    SysUser,
)
from services import workflow_service
from utils import now, to_iso

logger = logging.getLogger("qimei.complaint")


_TEAM_ROLE_LABELS = {
    "main_consultant": "主顾问",
    "writer": "文书顾问",
    "application_consultant": "申请顾问",
    "consultant": "顾问",
    "teacher": "班主任",
    "ai_assistant": "AI 助手",
}


def staff_targets(db: Session, student: StudentInfo) -> list[dict]:
    """返回需要通知的教职工及关系标签，供审计范围说明使用。"""
    targets: dict[int, str] = {}
    if student.class_teacher_id:
        targets.setdefault(student.class_teacher_id, "班主任")
    members = db.scalars(
        select(StudentTeamMember).where(
            StudentTeamMember.student_id == student.id,
            StudentTeamMember.status == "active",
        )
    ).all()
    for member in members:
        if member.user_id:
            targets.setdefault(
                member.user_id,
                _TEAM_ROLE_LABELS.get(member.team_role, member.team_role or "服务团队成员"),
            )
    progresses = db.scalars(
        select(ApplicationProgress).where(ApplicationProgress.student_id == student.id)
    ).all()
    for progress in progresses:
        if progress.handler_id:
            targets.setdefault(progress.handler_id, "进度负责人")
    return [{"user_id": user_id, "relation": relation} for user_id, relation in list(targets.items())[:10]]


def _student_display(db: Session, student: StudentInfo) -> str:
    if student.student_no:
        return student.student_no
    row = db.get(SysUser, student.user_id)
    if row and row.real_name:
        return row.real_name
    return f"学生{student.id}"


def _notify_staff(db: Session, student: StudentInfo, row: StudentComplaint) -> None:
    name = _student_display(db, student)
    for target in staff_targets(db, student):
        user_id = target["user_id"]
        try:
            notify_send(
                db,
                user_id=user_id,
                notification_type="qimei_complaint",
                title="学生提交了投诉/反馈",
                content=f"{name}：{row.summary}（{row.category}）",
                target_url="/qimei/?view=ops",
                related_type="student_complaint",
                related_id=row.id,
            )
        except Exception as exc:  # noqa: BLE001 - 通知失败不阻断已登记的投诉
            logger.warning("投诉通知发送失败 user=%s: %s", user_id, exc)


def complaint_to_dict(
    row: StudentComplaint,
    *,
    student_name: str | None = None,
    handler_name: str | None = None,
) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "student_name": student_name or "",
        "session_id": row.session_id,
        "message_id": row.message_id,
        "content": row.content,
        "summary": row.summary,
        "category": row.category,
        "summary_source": row.summary_source,
        "status": row.status,
        "handler_id": row.handler_id,
        "handler_name": handler_name or "",
        "handle_note": row.handle_note,
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }


def submit_from_chat(
    db: Session,
    student: StudentInfo,
    *,
    content: str,
    session_id: int | None,
    message_id: int | None,
) -> dict:
    summary = workflow_service.summarize_complaint(content, user=f"qimei-student-{student.id}")
    source = "m4_03"
    if not summary:
        summary = workflow_service.fallback_complaint_summary(content)
        source = "rule"
    row = StudentComplaint(
        student_id=student.id,
        session_id=session_id,
        message_id=message_id,
        content=content,
        summary=summary["summary"],
        category=summary["category"],
        summary_source=source,
        status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _notify_staff(db, student, row)
    db.commit()
    reply = (
        f"已收到你的反馈并登记给负责老师：{row.summary}（分类：{row.category}）。"
        "请留意机构正式渠道的后续处理。"
    )
    return {
        "reply": reply,
        "data": {
            "submitted": True,
            "complaint": complaint_to_dict(row),
        },
        "actions": [],
    }


def list_complaints(
    db: Session,
    *,
    status: str | None = None,
    student_id: int | None = None,
    limit: int = 100,
) -> list[dict]:
    stmt = select(StudentComplaint).order_by(desc(StudentComplaint.id))
    if status:
        stmt = stmt.where(StudentComplaint.status == status)
    if student_id:
        stmt = stmt.where(StudentComplaint.student_id == student_id)
    rows = db.scalars(stmt.limit(max(1, min(int(limit), 200)))).all()
    student_ids = {row.student_id for row in rows}
    handler_ids = {row.handler_id for row in rows if row.handler_id}
    names: dict[int, str] = {}
    if student_ids:
        students = db.scalars(select(StudentInfo).where(StudentInfo.id.in_(student_ids))).all()
        for student in students:
            names[student.id] = _student_display(db, student)
    handlers: dict[int, str] = {}
    if handler_ids:
        users = db.scalars(select(SysUser).where(SysUser.id.in_(handler_ids))).all()
        handlers = {user.id: user.real_name for user in users}
    return [
        complaint_to_dict(row, student_name=names.get(row.student_id), handler_name=handlers.get(row.handler_id))
        for row in rows
    ]


def handle_complaint(
    db: Session,
    user: AuthUser,
    complaint_id: int,
    *,
    status: str,
    note: str | None = None,
) -> dict:
    if status not in ("pending", "handled"):
        raise ApiError("无效的处理状态", code=4001, http_status=400)
    row = db.get(StudentComplaint, complaint_id)
    if row is None:
        raise ApiError("投诉记录不存在", code=4004, http_status=404)
    row.status = status
    if status == "handled":
        row.handler_id = user.id
    row.handle_note = (note or "").strip()[:2000] or None
    row.update_time = now()
    db.commit()
    db.refresh(row)
    student = db.get(StudentInfo, row.student_id)
    handler = db.get(SysUser, row.handler_id) if row.handler_id else None
    return complaint_to_dict(
        row,
        student_name=_student_display(db, student) if student else "",
        handler_name=handler.real_name if handler else "",
    )
