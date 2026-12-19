"""五大痛点落地：透明申请管理中心 / 学生数字档案与团队协作 / 沟通纪要与任务留痕。

本模块只读写齐镁 Owner 表与本人新建表，跨模块只读 student_score 等公共数据。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from clients import audit_write_or_raise, llm_invoke, notify_send
from deps import (
    GUARDIAN_SCOPES,
    AuthUser,
    can_confirm_documents,
    guardian_scopes,
    get_guardian_scopes,
    guardian_state,
    is_guardian_account,
    accessible_student_ids,
    get_student_by_user,
    require_own_student,
    require_student_access,
    resolve_student,
)
from exceptions import ApiError
from services.decision_service import claim, check_application
from models import (
    ApplicationProgress,
    StudentAccessLog,
    StudentApplicationEmail,
    StudentApplicationTask,
    StudentCommunicationRecord,
    StudentDocument,
    StudentEmailDigest,
    StudentGuardianAuthorization,
    StudentInfo,
    StudentLifeInterest,
    StudentMaterial,
    StudentOffer,
    StudentOperationLog,
    StudentPreDepartureItem,
    StudentProfileDetail,
    StudentProgressEvent,
    StudentTeamMember,
    StudentPsychProfile,
    SysRole,
    SysUser,
)
from services import notification_service as delivery
from utils import mask_contact, now, to_iso, today

TASK_TYPES = {
    "document": "文书", "material": "材料", "application": "网申", "communication": "沟通",
    "follow_up": "跟进", "deadline": "节点", "other": "其他",
}
TASK_STATUS = {"todo": "待办", "in_progress": "进行中", "done": "已完成", "cancelled": "已取消"}
TASK_PRIORITY = {"low": "低", "normal": "普通", "high": "高", "urgent": "紧急"}
MATERIAL_TYPES = {
    "transcript": "成绩单", "language_score": "语言成绩", "recommendation": "推荐信",
    "cv": "简历", "ps": "个人陈述", "certificate": "证书", "other": "其他",
}
TEAM_ROLES = {
    "main_consultant": "主顾问", "writer": "文书顾问", "application_consultant": "申请顾问",
    "ai_assistant": "AI 助手", "teacher": "班主任", "consultant": "顾问",
}
EMAIL_CATEGORIES = {
    "deadline": "截止提醒", "interview": "面试", "offer": "录取/结果", "material": "补件/材料",
    "visa": "签证", "other": "其他",
}
COMM_CHANNELS = {"meeting": "面谈", "wechat": "微信", "email": "邮件", "phone": "电话", "other": "其他"}
AI_NOTICE = "以上内容由 AI 辅助整理，仅基于已记录信息，不构成承诺，请人工核对后使用。"


# ============================================================
# 通用辅助
# ============================================================
def _parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    s = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19] if len(s) > 16 else s, fmt)
        except ValueError:
            continue
    raise ApiError(f"时间格式不正确：{value}", code=4001, http_status=400)


def _parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip().replace("T", " ")[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ApiError(f"日期格式不正确：{value}", code=4001, http_status=400) from exc


def _now_str() -> str:
    return now().strftime("%Y-%m-%d %H:%M:%S")


def _user_name(db: Session, user_id: int | None) -> str | None:
    if not user_id:
        return None
    user = db.get(SysUser, user_id)
    return user.real_name if user else None


def _student_user_id(db: Session, student_id: int) -> int | None:
    student = db.get(StudentInfo, student_id)
    return student.user_id if student else None


def _get_student(db: Session, student_id: int) -> StudentInfo:
    student = db.get(StudentInfo, student_id)
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    return student


def _resolve_student(db: Session, user: AuthUser, student_id: int | None = None) -> StudentInfo:
    if user.is_student:
        return require_own_student(db, user)
    if student_id is None:
        raise ApiError("缺少 student_id", code=4001, http_status=400)
    student = _get_student(db, student_id)
    require_student_access(db, user, student)
    return student


def _operation(
    db: Session,
    user: AuthUser | None,
    student_id: int,
    target_table: str,
    target_id: int | None,
    action: str,
    detail: str | None = None,
    application_id: int | None = None,
) -> StudentOperationLog:
    row = StudentOperationLog(
        student_id=student_id,
        application_id=application_id,
        target_table=target_table,
        target_id=target_id,
        action=action,
        detail=detail,
        operator_id=user.id if user else None,
        operator_name=user.real_name if user else "system",
    )
    db.add(row)
    return row


def _access(
    db: Session,
    user: AuthUser | None,
    student_id: int | None,
    action: str,
    resource: str,
    result: str = "ok",
    ip: str | None = None,
) -> None:
    db.add(
        StudentAccessLog(
            user_id=user.id if user else None,
            student_id=student_id,
            action=action,
            resource=resource,
            result=result,
            ip=ip,
        )
    )


def _notify(
    db: Session,
    user_id: int | None,
    notification_type: str,
    title: str,
    content: str,
    target_url: str = "/qimei/?view=workspace",
    related_type: str | None = None,
    related_id: int | None = None,
) -> None:
    if not user_id:
        return
    try:
        notify_send(
            db,
            user_id=user_id,
            notification_type=notification_type,
            title=title,
            content=content,
            target_url=target_url,
            related_type=related_type,
            related_id=related_id,
        )
    except Exception:
        # 通知失败不阻断主业务，发送结果会保留在本地 outbox（mock）或由调用方重试
        pass


def _notify_staff_team(db: Session, student: StudentInfo, title: str, content: str, exclude_user_id: int | None = None) -> None:
    targets: set[int] = set()
    if student.class_teacher_id:
        targets.add(student.class_teacher_id)
    members = db.scalars(
        select(StudentTeamMember).where(StudentTeamMember.student_id == student.id, StudentTeamMember.status == "active")
    ).all()
    for m in members:
        if m.user_id:
            targets.add(m.user_id)
    progresses = db.scalars(select(ApplicationProgress).where(ApplicationProgress.student_id == student.id)).all()
    for p in progresses:
        if p.handler_id:
            targets.add(p.handler_id)
    targets.discard(exclude_user_id)
    for uid in list(targets)[:10]:
        _notify(db, uid, "workspace_update", title, content, related_type="student", related_id=student.id)


def _is_staff_like(user: AuthUser) -> bool:
    return bool(user.is_staff)


def _require_staff_user(user: AuthUser, message: str = "仅工作人员可执行该操作") -> None:
    if not _is_staff_like(user):
        raise ApiError(message, code=4001, http_status=403)


# ============================================================
# 学生档案 / 团队
# ============================================================
def profile_to_dict(row: StudentProfileDetail | None) -> dict:
    if row is None:
        return {}
    return {
        "id": row.id,
        "student_id": row.student_id,
        "gpa": row.gpa,
        "language_scores": row.language_scores or {},
        "academic_background": row.academic_background,
        "experiences": row.experiences or [],
        "career_goal": row.career_goal,
        "target_country": row.target_country,
        "target_major": row.target_major,
        "strengths": row.strengths,
        "weaknesses": row.weaknesses,
        "source_notes": row.source_notes,
        "confirmed_by_student": row.confirmed_by_student,
        "confirmed_at": to_iso(row.confirmed_at),
        "updated_by": row.updated_by,
        "update_time": to_iso(row.update_time),
    }


PROFILE_FIELDS = [
    "gpa", "language_scores", "academic_background", "experiences", "career_goal",
    "target_country", "target_major", "strengths", "weaknesses", "source_notes",
]


def get_profile(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    row = db.scalar(select(StudentProfileDetail).where(StudentProfileDetail.student_id == student.id))
    _access(db, user, student.id, "profile.view", "student_profile_detail")
    db.commit()
    return {"student_id": student.id, "detail": profile_to_dict(row), "notice": AI_NOTICE}


def upsert_profile(db: Session, user: AuthUser, student_id: int | None, data: dict) -> dict:
    student = _resolve_student(db, user, student_id)
    if not (user.is_staff or student.user_id == user.id or user.is_manager):
        raise ApiError("无权修改该学生档案", code=4001, http_status=403)
    row = db.scalar(select(StudentProfileDetail).where(StudentProfileDetail.student_id == student.id))
    if row is None:
        row = StudentProfileDetail(student_id=student.id)
        db.add(row)
    changed = []
    for field in PROFILE_FIELDS:
        if field in data:
            value = data.get(field)
            if field == "language_scores" and isinstance(value, str):
                value = _safe_json(value, {})
            if field == "experiences" and isinstance(value, str):
                value = _safe_json(value, [])
            setattr(row, field, value)
            changed.append(field)
    row.updated_by = user.id
    row.confirmed_by_student = 0
    row.confirmed_at = None
    _operation(db, user, student.id, "student_profile_detail", row.id, "update", ",".join(changed))
    if changed:
        sid = _student_user_id(db, student.id)
        if sid and sid != user.id:
            _notify(db, sid, "profile_update", "学生档案已更新", f"服务团队更新了你的档案信息：{','.join(changed)}，请确认。")

    db.commit()
    db.refresh(row)
    return {"detail": profile_to_dict(row)}


def confirm_profile(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    if student.user_id != user.id and not user.is_manager:
        raise ApiError("仅学生本人可确认个人档案", code=4001, http_status=403)
    row = db.scalar(select(StudentProfileDetail).where(StudentProfileDetail.student_id == student.id))
    if row is None:
        raise ApiError("尚未建立档案，请先填写", code=4001, http_status=400)
    row.confirmed_by_student = 1
    row.confirmed_at = now()
    _operation(db, user, student.id, "student_profile_detail", row.id, "confirm")
    _notify_staff_team(db, student, "学生已确认档案", f"{student.school or ''}学生已确认数字档案", exclude_user_id=user.id)
    db.commit()
    return {"detail": profile_to_dict(row)}


def _safe_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def team_to_dict(db: Session, row: StudentTeamMember) -> dict:
    user = db.get(SysUser, row.user_id) if row.user_id else None
    role = db.get(SysRole, user.role_id) if user and user.role_id else None
    return {
        "id": row.id,
        "student_id": row.student_id,
        "user_id": row.user_id,
        "user_name": user.real_name if user else ("AI助手" if row.team_role == "ai_assistant" else None),
        "username": user.username if user else None,
        "role_code": role.role_code if role else None,
        "team_role": row.team_role,
        "team_role_label": TEAM_ROLES.get(row.team_role, row.team_role),
        "is_primary": bool(row.is_primary),
        "status": row.status,
        "assigned_by_name": _user_name(db, row.assigned_by),
        "assigned_at": to_iso(row.assigned_at),
        "removed_at": to_iso(row.removed_at),
        "note": row.note,
    }


def list_team(db: Session, user: AuthUser, student_id: int | None = None, include_inactive: bool = False) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentTeamMember).where(StudentTeamMember.student_id == student.id)
    if not include_inactive:
        q = q.where(StudentTeamMember.status == "active")
    rows = db.scalars(q.order_by(StudentTeamMember.is_primary.desc(), StudentTeamMember.id)).all()
    _access(db, user, student.id, "team.view", "student_team_member")
    db.commit()
    return {"student_id": student.id, "items": [team_to_dict(db, r) for r in rows]}


def add_team_member(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    team_role = str(data.get("team_role") or "consultant")
    if team_role not in TEAM_ROLES:
        raise ApiError("团队成员角色不合法", code=4001, http_status=400)
    target_user_id = data.get("user_id")
    if team_role != "ai_assistant":
        if not target_user_id:
            raise ApiError("缺少成员 user_id", code=4001, http_status=400)
        target = db.get(SysUser, int(target_user_id))
        if target is None:
            raise ApiError("成员用户不存在", code=4001, http_status=404)
        target_user_id = int(target_user_id)
    else:
        target_user_id = None
    existing = db.scalar(
        select(StudentTeamMember).where(
            StudentTeamMember.student_id == student.id,
            StudentTeamMember.user_id == target_user_id,
            StudentTeamMember.team_role == team_role,
        )
    )
    if existing and existing.status == "active":
        raise ApiError("该成员角色已在团队中", code=4001, http_status=400)
    if existing:
        existing.status = "active"
        existing.removed_at = None
        existing.assigned_by = user.id
        existing.assigned_at = now()
        row = existing
    else:
        row = StudentTeamMember(
            student_id=student.id,
            user_id=target_user_id,
            team_role=team_role,
            is_primary=1 if (data.get("is_primary") and team_role == "main_consultant") else 0,
            status="active",
            assigned_by=user.id,
            assigned_at=now(),
            note=data.get("note"),
        )
        db.add(row)
        db.flush()
    if team_role == "main_consultant" and (data.get("is_primary") or data.get("set_main")):
        others = db.scalars(
            select(StudentTeamMember).where(
                StudentTeamMember.student_id == student.id,
                StudentTeamMember.team_role == "main_consultant",
                StudentTeamMember.status == "active",
            )
        ).all()
        for o in others:
            o.is_primary = 1 if o.id == row.id else 0
        if target_user_id:
            for p in db.scalars(select(ApplicationProgress).where(ApplicationProgress.student_id == student.id)).all():
                p.handler_id = target_user_id
    _operation(db, user, student.id, "student_team_member", row.id, "assign", f"{team_role} -> {target_user_id}")
    if target_user_id:
        _notify(db, target_user_id, "team_assigned", "你加入了学生服务团队", f"学生 {student.student_no or student.id} 新增团队角色：{TEAM_ROLES.get(team_role, team_role)}")
    db.commit()
    db.refresh(row)
    return {"member": team_to_dict(db, row)}


def remove_team_member(db: Session, user: AuthUser, member_id: int) -> dict:
    _require_staff_user(user)
    row = db.get(StudentTeamMember, member_id)
    if row is None:
        raise ApiError("团队成员不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    row.status = "inactive"
    row.removed_at = now()
    if row.is_primary and row.team_role == "main_consultant":
        row.is_primary = 0
    _operation(db, user, student.id, "student_team_member", row.id, "remove")
    db.commit()
    return {"member": team_to_dict(db, row)}


# ============================================================
# 申请中心（ApplicationProgress 扩展 + 子资源）
# ============================================================
# 学生与受托监护人共用公开字段。工作人员的原有视图保持完整。
_TASK_FIELDS = (
    "id", "student_id", "application_id", "title", "description", "task_type", "task_type_label",
    "owner_name", "due_at", "priority", "priority_label", "status", "status_label",
    "overdue", "completed_at", "create_time", "update_time",
)
_APPLICATION_FIELDS = (
    "id", "student_id", "target_school", "target_major", "country", "degree", "intake",
    "stage", "progress_detail", "deadline", "next_action", "handler_name", "application_no",
    "portal_url", "submitted_at", "app_status", "create_time", "update_time",
)
_JOURNAL_FIELDS = (
    "id", "student_id", "application_id", "channel", "channel_label", "title",
    "content", "occurred_at", "source", "create_time",
)
# 旧版提取的纪要草稿默认可见，且描述直接嵌入了内部沟通标题。
_MINUTES_PREFIX = "来源：沟通记录 #"


def _fields(data: dict, keys: tuple[str, ...]) -> dict:
    return {key: data[key] for key in keys if key in data}


def _task_query(user: AuthUser, student_id: int):
    q = select(StudentApplicationTask).where(StudentApplicationTask.student_id == student_id)
    if not user.is_staff:
        q = q.where(
            StudentApplicationTask.student_visible == 1,
            or_(StudentApplicationTask.description.is_(None),
                ~StudentApplicationTask.description.startswith(_MINUTES_PREFIX)),
        )
    return q


def _communication_query(user: AuthUser, student: StudentInfo):
    q = select(StudentCommunicationRecord).where(StudentCommunicationRecord.student_id == student.id)
    if not user.is_staff:
        # 核对纪要不等于公开。旧数据缺少来源或作者时不展示。
        q = q.where(
            StudentCommunicationRecord.source == "student",
            StudentCommunicationRecord.recorded_by.is_not(None),
            StudentCommunicationRecord.recorded_by == student.user_id,
        )
    return q


def _application_summary_counts(db: Session, row: ApplicationProgress, task_query, scopes) -> dict:
    counts = {}
    if "tasks" in scopes:
        tasks = db.scalars(task_query).all()
        pending = [t for t in tasks if t.status in ("todo", "in_progress")]
        counts.update(task_total=len(tasks), task_open=len(pending),
                      task_overdue=sum(1 for t in pending if t.due_at and t.due_at < now()))
    if "materials" in scopes:
        materials = db.scalars(select(StudentMaterial).where(
            StudentMaterial.student_id == row.student_id, StudentMaterial.application_id == row.id,
            StudentMaterial.is_current == 1,
        )).all()
        counts.update(material_total=len(materials),
                      material_issue=sum(1 for m in materials if m.verify_status == "issue"))
    return counts


def application_to_dict(db: Session, row: ApplicationProgress, user: AuthUser, detail: bool = False) -> dict:
    handler = db.get(SysUser, row.handler_id) if row.handler_id else None
    data = {
        "id": row.id,
        "student_id": row.student_id,
        "target_school": row.target_school,
        "target_major": row.target_major,
        "country": row.country,
        "degree": row.degree,
        "intake": row.intake,
        "stage": row.stage,
        "progress_detail": row.progress_detail,
        "deadline": to_iso(row.deadline),
        "next_action": row.next_action,
        "handler_id": row.handler_id,
        "handler_name": handler.real_name if handler else None,
        "sla_days": row.sla_days,
        "application_no": row.application_no,
        "portal_url": row.portal_url,
        "submitted_at": to_iso(row.submitted_at),
        "submitted_by": row.submitted_by,
        "submitted_by_name": _user_name(db, row.submitted_by),
        "confirmation_email": row.confirmation_email,
        "app_status": row.app_status,
        "notes": row.notes,
        "priority": row.priority,
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }
    if not user.is_staff:
        data = _fields(data, _APPLICATION_FIELDS)
    tasks = _task_query(user, row.student_id).where(StudentApplicationTask.application_id == row.id)
    scopes = GUARDIAN_SCOPES
    if user.is_guardian:
        scopes = get_guardian_scopes(db, user.id, row.student_id)
        data.pop("portal_url", None)
        if "progress" not in scopes:
            for field in ("progress_detail", "next_action", "stage"):
                data.pop(field, None)
    if "progress" in scopes:
        from services.progress_service import compute_sla
        data.update(source="application_progress", last_change=to_iso(row.update_time or row.create_time),
                    hard_deadline=to_iso(row.deadline), estimated_at=None, update_sla=compute_sla(row))
    data.update(_application_summary_counts(db, row, tasks, scopes))
    if detail:
        events = db.scalars(
            select(StudentProgressEvent).where(StudentProgressEvent.progress_id == row.id, StudentProgressEvent.student_id == row.student_id).order_by(StudentProgressEvent.create_time.desc()).limit(30)
        ).all()
        data["events"] = [
            {
                "id": e.id, "event_type": e.event_type, "title": e.title, "detail": e.detail,
                "stage": e.stage, "evidence": e.evidence or [], "operator_id": e.operator_id,
                "operator_name": e.operator_name, "create_time": to_iso(e.create_time),
            }
            for e in events
        ]
        student = _get_student(db, row.student_id)
        communications = _communication_query(user, student).where(StudentCommunicationRecord.application_id == row.id)
        data["tasks"] = [task_to_dict(db, t, user) for t in db.scalars(
            tasks.order_by(StudentApplicationTask.id.desc()).limit(50)
        )]
        data["materials"] = [material_to_dict(db, m) for m in db.scalars(select(StudentMaterial).where(
            StudentMaterial.student_id == row.student_id, StudentMaterial.application_id == row.id,
            StudentMaterial.is_current == 1,
        ).order_by(StudentMaterial.id.desc()).limit(50))]
        data["email_digests"] = [digest_to_dict(d) for d in db.scalars(select(StudentEmailDigest).where(
            StudentEmailDigest.student_id == row.student_id, StudentEmailDigest.application_id == row.id,
        ).order_by(StudentEmailDigest.id.desc()).limit(30))]
        data["communications"] = [comm_to_dict(c, user) for c in db.scalars(
            communications.order_by(StudentCommunicationRecord.id.desc()).limit(30)
        )]
    return data


def list_applications(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    student = resolve_student(db, user, student_id)
    rows = db.scalars(select(ApplicationProgress).where(ApplicationProgress.student_id == student.id).order_by(ApplicationProgress.id.desc())).all()
    _access(db, user, student.id, "applications.view", "application_progress")
    db.commit()
    return {"student_id": student.id, "items": [application_to_dict(db, r, user) for r in rows], "student_name": _student_display_name(db, student)}


def _student_display_name(db: Session, student: StudentInfo) -> str:
    user = db.get(SysUser, student.user_id) if student.user_id else None
    return (user.real_name if user else None) or student.student_no or f"学生{student.id}"


def get_application(db: Session, user: AuthUser, application_id: int) -> dict:
    row = db.get(ApplicationProgress, application_id)
    if row is None:
        raise ApiError("申请项目不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    if user.is_guardian:
        raise ApiError("监护人仅可通过授权总览查看", code=4001, http_status=403)
    _access(db, user, student.id, "application.view", f"application_progress:{application_id}")
    db.commit()
    return {"application": application_to_dict(db, row, user, detail=True), "student_name": _student_display_name(db, student)}


def create_application(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    school = str(data.get("target_school") or "").strip()
    if not school:
        raise ApiError("缺少目标院校", code=4001, http_status=400)
    row = ApplicationProgress(
        student_id=student.id,
        target_school=school,
        target_major=data.get("target_major"),
        stage=str(data.get("stage") or "document_prep"),
        progress_detail=data.get("progress_detail"),
        deadline=_parse_date(data.get("deadline")),
        next_action=data.get("next_action"),
        handler_id=int(data.get("handler_id") or user.id),
        sla_days=int(data.get("sla_days") or 7),
        country=data.get("country"),
        degree=data.get("degree"),
        intake=data.get("intake"),
        application_no=data.get("application_no"),
        portal_url=data.get("portal_url"),
        submitted_at=_parse_dt(data.get("submitted_at")),
        submitted_by=int(data.get("submitted_by") or 0) or None,
        confirmation_email=data.get("confirmation_email"),
        app_status=str(data.get("app_status") or "active"),
        notes=data.get("notes"),
        priority=str(data.get("priority") or "normal"),
    )
    db.add(row)
    db.flush()
    db.add(StudentProgressEvent(
        progress_id=row.id, student_id=student.id, event_type="create",
        title="创建申请项目", detail=f"{row.target_school} {row.target_major or ''}",
        stage=row.stage, operator_id=user.id, operator_name=user.real_name,
    ))
    _operation(db, user, student.id, "application_progress", row.id, "create", school, row.id)
    sid = _student_user_id(db, student.id)
    _notify(db, sid, "application_created", "新增申请项目", f"你的申请项目已创建：{row.target_school} {row.target_major or ''}", related_type="application", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"application": application_to_dict(db, row, user, detail=True)}


APPLICATION_FIELDS = [
    "target_school", "target_major", "country", "degree", "intake", "stage",
    "progress_detail", "next_action", "handler_id", "sla_days", "application_no",
    "portal_url", "confirmation_email", "app_status", "notes", "priority", "deadline",
    "submitted_at", "submitted_by",
]


def update_application(db: Session, user: AuthUser, application_id: int, data: dict) -> dict:
    _require_staff_user(user)
    row = db.get(ApplicationProgress, application_id)
    if row is None:
        raise ApiError("申请项目不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    old_stage = row.stage
    changed = []
    for field in APPLICATION_FIELDS:
        if field in data:
            value = data.get(field)
            if field in ("deadline",):
                value = _parse_date(value)
            elif field in ("submitted_at",):
                value = _parse_dt(value)
            elif field in ("handler_id", "submitted_by"):
                value = int(value) if value not in (None, "") else None
            elif field == "sla_days":
                value = int(value) if value not in (None, "") else 7
            setattr(row, field, value)
            changed.append(field)
    if not changed:
        return {"application": application_to_dict(db, row, user, detail=True)}
    if old_stage != row.stage:
        db.add(StudentProgressEvent(
            progress_id=row.id, student_id=student.id, event_type="stage_change",
            title=f"阶段更新：{old_stage} → {row.stage}", detail=row.progress_detail,
            stage=row.stage, operator_id=user.id, operator_name=user.real_name,
            evidence=data.get("evidence") or None,
        ))
    _operation(db, user, student.id, "application_progress", row.id, "update", ",".join(changed), row.id)
    sid = _student_user_id(db, student.id)
    _notify(db, sid, "application_updated", "申请项目已更新", f"{row.target_school} {row.target_major or ''} 的信息有更新，请查看。", related_type="application", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"application": application_to_dict(db, row, user, detail=True)}


# ============================================================
# 任务管理
# ============================================================
def task_to_dict(db: Session, row: StudentApplicationTask, user: AuthUser) -> dict:
    overdue = bool(row.status in ("todo", "in_progress") and row.due_at and row.due_at < now())
    data = {
        "id": row.id,
        "student_id": row.student_id,
        "student_name": _student_display_name(db, db.get(StudentInfo, row.student_id)) if db.get(StudentInfo, row.student_id) else None,
        "application_id": row.application_id,
        "task_type": row.task_type,
        "task_type_label": TASK_TYPES.get(row.task_type, row.task_type),
        "title": row.title,
        "description": row.description,
        "owner_id": row.owner_id,
        "owner_name": _user_name(db, row.owner_id),
        "due_at": to_iso(row.due_at),
        "priority": row.priority,
        "priority_label": TASK_PRIORITY.get(row.priority, row.priority),
        "status": row.status,
        "status_label": TASK_STATUS.get(row.status, row.status),
        "overdue": overdue,
        "completed_at": to_iso(row.completed_at),
        "result": row.result,
        "student_visible": bool(row.student_visible),
        "created_by": row.created_by,
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }
    return data if user.is_staff else _fields(data, _TASK_FIELDS)


def list_tasks(db: Session, user: AuthUser, filters: dict | None = None) -> dict:
    filters = filters or {}
    if user.is_student or filters.get("student_id") is not None:
        student = resolve_student(db, user, filters.get("student_id"))
        q = _task_query(user, student.id)
    else:
        _require_staff_user(user)
        q = select(StudentApplicationTask).where(StudentApplicationTask.student_id.in_(accessible_student_ids(db, user)))
    if filters.get("application_id"):
        q = q.where(StudentApplicationTask.application_id == int(filters["application_id"]))
    if filters.get("status"):
        q = q.where(StudentApplicationTask.status == filters["status"])
    if filters.get("owner_id"):
        q = q.where(StudentApplicationTask.owner_id == int(filters["owner_id"]))
    if filters.get("mine"):
        q = q.where(StudentApplicationTask.owner_id == user.id)
    if filters.get("overdue"):
        q = q.where(StudentApplicationTask.status.in_(["todo", "in_progress"]), StudentApplicationTask.due_at < now())
    rows = db.scalars(q.order_by(StudentApplicationTask.due_at.asc(), StudentApplicationTask.id.desc()).limit(500)).all()
    summary = {
        "total": len(rows),
        "todo": len([r for r in rows if r.status == "todo"]),
        "in_progress": len([r for r in rows if r.status == "in_progress"]),
        "done": len([r for r in rows if r.status == "done"]),
        "overdue": len([r for r in rows if r.status in ("todo", "in_progress") and r.due_at and r.due_at < now()]),
    }
    return {"items": [task_to_dict(db, r, user) for r in rows], "summary": summary}


def _visibility_flag(value: Any) -> int:
    if value in (0, "0", "false"):
        return 0
    if value in (1, "1", "true"):
        return 1
    raise ApiError("任务可见标记无效", code=4001, http_status=400)


def _public_task(row: StudentApplicationTask) -> bool:
    return row.student_visible == 1 and not (row.description or "").startswith(_MINUTES_PREFIX)


def _can_notify_owner(db: Session, row: StudentApplicationTask) -> bool:
    owner = db.get(SysUser, row.owner_id) if row.owner_id else None
    if not owner:
        return False
    if owner.user_type == "student":
        return _public_task(row) and owner.id == _student_user_id(db, row.student_id)
    return owner.user_type in ("employee", "admin")


def create_task(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    title = str(data.get("title") or "").strip()
    if not title:
        raise ApiError("缺少任务标题", code=4001, http_status=400)
    owner_id = int(data.get("owner_id") or user.id)
    if db.get(SysUser, owner_id) is None:
        raise ApiError("任务负责人不存在", code=4001, http_status=404)
    application_id = data.get("application_id")
    if application_id:
        app = db.get(ApplicationProgress, int(application_id))
        if app is None or app.student_id != student.id:
            raise ApiError("关联的申请项目不存在", code=4001, http_status=400)
        application_id = app.id
    row = StudentApplicationTask(
        student_id=student.id,
        application_id=application_id,
        task_type=str(data.get("task_type") or "other"),
        title=title,
        description=data.get("description"),
        owner_id=owner_id,
        due_at=_parse_dt(data.get("due_at")),
        priority=str(data.get("priority") or "normal"),
        status="todo",
        student_visible=_visibility_flag(data.get("student_visible", 1)),
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_application_task", row.id, "create", title, row.application_id)
    if _can_notify_owner(db, row):
        _notify(db, owner_id, "task_assigned", "你有一个新的学生服务任务", f"{_student_display_name(db, student)}：{title}，截止 {to_iso(row.due_at) or '未设置'}", related_type="task", related_id=row.id)
    if _public_task(row):
        sid = _student_user_id(db, student.id)
        if sid and sid != owner_id:
            _notify(db, sid, "student_task", "有一个与你相关的待办", title, related_type="task", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"task": task_to_dict(db, row, user)}


def update_task(db: Session, user: AuthUser, task_id: int, data: dict) -> dict:
    _require_staff_user(user)
    row = db.get(StudentApplicationTask, task_id)
    if row is None:
        raise ApiError("任务不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    if not (user.is_manager or user.is_admin or row.owner_id == user.id or row.created_by == user.id):
        # 拥有学生访问权的工作人员可协作更新，但需记录操作人
        pass
    old_status = row.status
    changed = []
    for field in ["task_type", "title", "description", "owner_id", "due_at", "priority", "status", "result", "student_visible"]:
        if field in data:
            value = data.get(field)
            if field == "due_at":
                value = _parse_dt(value)
            elif field == "owner_id":
                value = int(value) if value else None
            elif field == "student_visible":
                value = _visibility_flag(value)
            setattr(row, field, value)
            changed.append(field)
    if row.status == "done" and old_status != "done":
        row.completed_at = now()
    elif row.status != "done":
        row.completed_at = None
    if not changed:
        return {"task": task_to_dict(db, row, user)}
    _operation(db, user, student.id, "student_application_task", row.id, "update", ",".join(changed), row.application_id)
    if row.status == "done" and old_status != "done" and _public_task(row):
        sid = _student_user_id(db, student.id)
        if sid:
            _notify(db, sid, "task_done", "服务任务已完成", f"{row.title} 已完成", related_type="task", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"task": task_to_dict(db, row, user)}


def scan_task_reminders(db: Session, *, current: datetime | None = None) -> dict:
    """定时扫描任务：即将到期/已逾期未完成任务提醒负责人，每日最多一次。"""
    current = current or now()
    t = current.date()
    rows = db.scalars(
        select(StudentApplicationTask).where(
            StudentApplicationTask.status.in_(["todo", "in_progress"]),
            StudentApplicationTask.due_at.is_not(None),
            StudentApplicationTask.due_at <= current + timedelta(days=1),
            or_(StudentApplicationTask.reminder_sent_date.is_(None), StudentApplicationTask.reminder_sent_date != t),
        ).order_by(StudentApplicationTask.id)
    ).all()
    stats = delivery.counters()
    for row in rows:
        if not _can_notify_owner(db, row):
            stats["skipped"] += 1
            continue
        status = delivery.submit(db, "task_reminder", row.id, row.student_id, row.owner_id, current)
        stats[status] += 1
    db.commit()
    return {"scanned": len(rows), **stats}


# ============================================================
# 材料管理
# ============================================================
def material_to_dict(db: Session, row: StudentMaterial) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "application_id": row.application_id,
        "task_id": row.task_id, "submission_method": "提交材料链接或说明",
        "declaration_target": {"target_type":"material","target_id":row.id,"version_no":row.version_no}
        if row.is_current and row.verify_status != "issue" else None,
        "material_type": row.material_type,
        "material_type_label": MATERIAL_TYPES.get(row.material_type, row.material_type),
        "title": row.title,
        "version_no": row.version_no,
        "file_url": row.file_url,
        "content": row.content,
        "source": row.source,
        "verify_status": row.verify_status,
        "verify_note": row.verify_note,
        "submit_status": row.submit_status,
        "submit_deadline": to_iso(row.submit_deadline),
        "is_current": bool(row.is_current),
        "previous_id": row.previous_id,
        "uploaded_by": row.uploaded_by,
        "uploaded_by_name": _user_name(db, row.uploaded_by),
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }


def list_materials(db: Session, user: AuthUser, student_id: int | None = None, application_id: int | None = None, current_only: bool = True) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentMaterial).where(StudentMaterial.student_id == student.id)
    if application_id:
        q = q.where(StudentMaterial.application_id == application_id)
    if current_only:
        q = q.where(StudentMaterial.is_current == 1)
    rows = db.scalars(q.order_by(StudentMaterial.id.desc()).limit(300)).all()
    _access(db, user, student.id, "materials.view", "student_material")
    db.commit()
    return {"student_id": student.id, "items": [material_to_dict(db, r) for r in rows]}


def create_material(db: Session, user: AuthUser, data: dict) -> dict:
    student = _resolve_student(db, user, data.get("student_id"))
    if not (user.is_staff or student.user_id == user.id or user.is_manager):
        raise ApiError("无权上传该学生的材料", code=4001, http_status=403)
    application_id = data.get("application_id")
    if application_id:
        app = db.get(ApplicationProgress, int(application_id))
        if app is None or app.student_id != student.id:
            raise ApiError("关联的申请项目不存在", code=4001, http_status=400)
        application_id = app.id
    previous = None
    if data.get("previous_id"):
        previous = db.get(StudentMaterial, int(data["previous_id"]), with_for_update=True, populate_existing=True)
        if previous is None or previous.student_id != student.id:
            raise ApiError("原版本材料不存在", code=4001, http_status=404)
    if not any(str(data.get(k) or "").strip() for k in ("file_url","content")):
        raise ApiError("请提交材料链接或说明", http_status=400)
    if data.get("file_url") and not str(data["file_url"]).lower().startswith(("https://","http://")):
        raise ApiError("材料链接需为 HTTP 或 HTTPS 地址", http_status=400)
    task_id = data.get("task_id") or (previous.task_id if previous else None)
    if previous and previous.task_id and previous.task_id != task_id:
        raise ApiError("同一材料的重交版本不得更换任务", http_status=409)
    task = db.get(StudentApplicationTask, task_id, with_for_update=True, populate_existing=True) if task_id else None
    if task_id:
        if (not task or task.student_id != student.id or
                user.is_student and (task.owner_id != user.id or not _public_task(task))):
            raise ApiError("任务不可用", http_status=403)
        if application_id is None:
            application_id = task.application_id
        if task.application_id != application_id:
            raise ApiError("任务所属申请不匹配",http_status=400)
    if previous:
        if "application_id" not in data and not task:
            application_id = previous.application_id
        if (not previous.is_current or previous.application_id != application_id or
                previous.material_type != data.get("material_type",previous.material_type)):
            raise ApiError("原材料已被替换或项目、类型不一致",http_status=409)
    row = StudentMaterial(
        task_id=task_id,
        student_id=student.id,
        application_id=application_id,
        material_type=str(data.get("material_type") or (previous.material_type if previous else "other")),
        title=str(data.get("title") or "").strip(),
        version_no=(previous.version_no + 1) if previous else 1,
        file_url=data.get("file_url"),
        content=data.get("content"),
        source="student" if user.id == student.user_id else "consultant",
        verify_status="pending",
        submit_status="not_submitted",
        submit_deadline=(task.due_at.date() if task and task.due_at else _parse_date(data.get("submit_deadline"))
                         or (previous.submit_deadline if previous else None)),
        is_current=1,
        previous_id=previous.id if previous else None,
        uploaded_by=user.id,
    )
    if not row.title:
        raise ApiError("缺少材料标题", code=4001, http_status=400)
    if previous:
        previous.is_current = 0
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_material", row.id, "create", f"{row.material_type} v{row.version_no}", row.application_id)
    if user.id == student.user_id:
        _notify_staff_team(db, student, "学生上传了新材料", f"{_student_display_name(db, student)} 上传材料：{row.title} v{row.version_no}", exclude_user_id=user.id)
    db.commit()
    db.refresh(row)
    return {"material": material_to_dict(db, row)}


def verify_material(db: Session, user: AuthUser, material_id: int, data: dict) -> dict:
    _require_staff_user(user)
    row = db.get(StudentMaterial, material_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise ApiError("材料不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    if not row.is_current:
        raise ApiError("请核验最新版本",http_status=409)
    status = str(data.get("verify_status") or row.verify_status)
    if status not in ("pending", "verified", "issue"):
        raise ApiError("核验状态不合法", code=4001, http_status=400)
    if status == "issue" and row.task_id:
        task = db.get(StudentApplicationTask, row.task_id, with_for_update=True, populate_existing=True)
        if (task and task.student_id == student.id and task.application_id == row.application_id
                and task.owner_id == student.user_id and task.task_type == "material"
                and task.status == "done" and _public_task(task)):
            task.status = "todo"
            task.completed_at = task.reminder_sent_date = None
            _operation(db, user, student.id, "student_application_task", task.id, "material_returned",
                       "材料退回，等待补交", row.application_id)
        row.submit_status = "not_submitted"
    row.verify_status = status
    row.verify_note = data.get("verify_note", row.verify_note)
    if "submit_status" in data:
        if data["submit_status"] not in ("not_submitted", "submitted"):
            raise ApiError("提交状态不合法", code=4001, http_status=400)
        if data["submit_status"] == "submitted" and status == "issue":
            raise ApiError("材料存在疑点，请先处理后再标记已提交", code=4001, http_status=400)
        row.submit_status = data["submit_status"]
    _operation(db, user, student.id, "student_material", row.id, "verify", f"{status} {row.verify_note or ''}", row.application_id)
    sid = _student_user_id(db, student.id)
    if status == "issue":
        _notify(db, sid, "material_issue", "材料需要补充或核对", f"{row.title}：{row.verify_note or '顾问已标记疑点，请核对来源与内容'}", related_id=row.id)
    elif status == "verified":
        _notify(db, sid, "material_verified", "材料已核验通过", f"{row.title} 已核验通过", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"material": material_to_dict(db, row)}


# ============================================================
# 申请邮箱协作
# ============================================================
def _email_auth_to_dict(row: StudentApplicationEmail) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "application_id": row.application_id,
        "email_address_masked": mask_contact(row.email_address),
        "owner_type": row.owner_type,
        "revision": row.revision,
        "authorization_status": row.authorization_status,
        "authorization_scope": row.authorization_scope,
        "authorized_by": row.authorized_by,
        "authorized_at": to_iso(row.authorized_at),
        "revoked_at": to_iso(row.revoked_at),
        "note": row.note,
        "create_time": to_iso(row.create_time),
    }


def list_email_auths(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    rows = db.scalars(select(StudentApplicationEmail).where(StudentApplicationEmail.student_id == student.id).order_by(StudentApplicationEmail.id.desc()).limit(100)).all()
    _access(db, user, student.id, "email_auth.view", "student_application_email")
    db.commit()
    return {"items": [_email_auth_to_dict(r) for r in rows]}


def create_email_auth(db: Session, user: AuthUser, data: dict) -> dict:
    student = _resolve_student(db, user, data.get("student_id"))
    if not (user.is_staff or student.user_id == user.id or user.is_manager):
        raise ApiError("无权操作该学生申请邮箱", code=4001, http_status=403)
    email_address = str(data.get("email_address") or "").strip()
    if "@" not in email_address:
        raise ApiError("请填写有效的申请邮箱地址", code=4001, http_status=400)
    check_application(db, student.id, data.get("application_id"))
    if data.get("authorization_status", "pending") != "pending":
        raise ApiError("请先登记邮箱，再由本人核对授权范围", http_status=403)
    row = StudentApplicationEmail(
        student_id=student.id,
        application_id=data.get("application_id"),
        email_address=email_address,
        owner_type="student",
        authorization_status=str(data.get("authorization_status") or "pending"),
        authorization_scope=data.get("authorization_scope") or "协助查看申请往来、同步重要截止/面试/补件信息",
        authorized_by=None,
        authorized_at=None,
        note=data.get("note"),
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_application_email", row.id, "create")
    if user.id != student.user_id:
        sid = _student_user_id(db, student.id)
        _notify(db, sid, "email_auth_request", "顾问申请协助处理申请邮箱", "请确认是否授权顾问协助查看申请往来（你保留邮箱主体控制权，可随时撤销）", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"email_auth": _email_auth_to_dict(row)}


def update_email_auth(db: Session, user: AuthUser, auth_id: int, data: dict) -> dict:
    row = db.get(StudentApplicationEmail, auth_id)
    if row is None:
        raise ApiError("申请邮箱授权不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    status = data.get("authorization_status")
    if status and (not user.is_student or student.user_id != user.id):
        raise ApiError("仅学生本人可决定授权", http_status=403)
    if status and status not in ("authorized", "revoked"):
        raise ApiError("不支持该授权状态", http_status=400)
    scope = str(data.get("authorization_scope", row.authorization_scope) or "").strip()
    changed = scope != row.authorization_scope
    if status == "authorized" and (changed or not scope):
        raise ApiError("范围变动后请重新查看并授权", http_status=409)
    claim(db, row, data, required=status == "authorized")
    if changed:
        row.authorization_scope = scope
        row.authorization_status = "pending"
        row.authorized_by = row.authorized_at = None
    if status == "authorized":
        row.authorized_by, row.authorized_at, row.revoked_at = user.id, now(), None
    if status == "revoked":
        row.revoked_at = now()
    if status:
        row.authorization_status = status
    if "note" in data:
        row.note = data.get("note")
    _operation(db, user, student.id, "student_application_email", row.id, "update", row.authorization_status)
    db.commit()
    db.refresh(row)
    return {"email_auth": _email_auth_to_dict(row)}


def digest_to_dict(row: StudentEmailDigest) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "application_id": row.application_id,
        "task_id": row.task_id, "receipt": "read" if row.acknowledged else "unread",
        "email_account_masked": row.email_account_masked,
        "subject": row.subject,
        "sender_masked": row.sender_masked,
        "category": row.category,
        "category_label": EMAIL_CATEGORIES.get(row.category, row.category),
        "summary": row.summary,
        "body_excerpt": row.body_excerpt,
        "received_at": to_iso(row.received_at),
        "action_required": bool(row.action_required),
        "acknowledged": bool(row.acknowledged),
        "acknowledged_at": to_iso(row.acknowledged_at),
        "source": row.source,
        "create_time": to_iso(row.create_time),
    }


def list_email_digests(db: Session, user: AuthUser, student_id: int | None = None, application_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentEmailDigest).where(StudentEmailDigest.student_id == student.id)
    if application_id:
        q = q.where(StudentEmailDigest.application_id == application_id)
    rows = db.scalars(q.order_by(StudentEmailDigest.id.desc()).limit(200)).all()
    _access(db, user, student.id, "email_digest.view", "student_email_digest")
    db.commit()
    return {"items": [digest_to_dict(r) for r in rows]}


def create_email_digest(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    auth = db.scalar(select(StudentApplicationEmail).where(
        StudentApplicationEmail.id == data.get("related_email_id"),
        StudentApplicationEmail.student_id == student.id).with_for_update().execution_options(populate_existing=True))
    if (not auth or auth.authorization_status != "authorized" or not auth.authorized_at
            or auth.authorized_by != student.user_id or auth.revoked_at or not auth.authorization_scope
            or auth.application_id != data.get("application_id")
            or data.get("email_account", auth.email_address) != auth.email_address):
        raise ApiError("需关联有效的本人邮箱授权及同一申请", http_status=403)
    check_application(db, student.id, auth.application_id)
    row = StudentEmailDigest(
        student_id=student.id,
        application_id=data.get("application_id"),
        email_account_masked=mask_contact(auth.email_address),
        subject=str(data.get("subject") or "").strip(),
        sender_masked=mask_contact(data.get("sender")),
        category=str(data.get("category") or "other"),
        summary=data.get("summary"),
        body_excerpt=data.get("body_excerpt"),
        received_at=_parse_dt(data.get("received_at")) or now(),
        action_required=int(bool(data.get("action_required"))),
        source="manual",
        related_email_id=data.get("related_email_id"),
    )
    if not row.subject:
        raise ApiError("缺少邮件主题", code=4001, http_status=400)
    db.add(row)
    db.flush()
    if row.action_required and row.category == "material":
        due = _parse_dt(data.get("due_at"))
        if not row.application_id or not due:
            raise ApiError("补件要求需指定申请及截止时间 due_at", http_status=400)
        task = StudentApplicationTask(student_id=student.id, application_id=row.application_id, owner_id=student.user_id,
            task_type="material", title=row.subject, due_at=due, origin_key=f"email:{row.id}", created_by=user.id)
        db.add(task)
        db.flush()
        row.task_id = task.id
    _operation(db, user, student.id, "student_email_digest", row.id, "create", row.subject, row.application_id)
    sid = _student_user_id(db, student.id)
    _notify(db, sid, "email_digest", "有新的申请邮件摘要",
            "请登录查看相关要求和截止时间。" if row.task_id else "请登录查看邮件摘要。",
            related_type="task" if row.task_id else None, related_id=row.task_id or row.id)
    db.commit()
    db.refresh(row)
    return {"digest": digest_to_dict(row)}


def ack_email_digest(db: Session, user: AuthUser, digest_id: int) -> dict:
    row = db.get(StudentEmailDigest, digest_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise ApiError("邮件摘要不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    if not user.is_student or student.user_id != user.id:
        raise ApiError("仅学生本人可确认已读", code=4001, http_status=403)
    if row.acknowledged and row.acknowledged_by == user.id:
        return {"digest": digest_to_dict(row)}
    row.acknowledged = 1
    row.acknowledged_at = now()
    row.acknowledged_by = user.id
    _operation(db, user, student.id, "student_email_digest", row.id, "ack")
    db.commit()
    return {"digest": digest_to_dict(row)}


# ============================================================
# 沟通记录 / AI 纪要 / 待办抽取
# ============================================================
def comm_to_dict(row: StudentCommunicationRecord, user: AuthUser) -> dict:
    data = {
        "id": row.id,
        "student_id": row.student_id,
        "application_id": row.application_id,
        "channel": row.channel,
        "channel_label": COMM_CHANNELS.get(row.channel, row.channel),
        "title": row.title,
        "content": row.content,
        "occurred_at": to_iso(row.occurred_at),
        "recorded_by": row.recorded_by,
        "participants": row.participants,
        "ai_summary": row.ai_summary,
        "ai_summary_confirmed": bool(row.ai_summary_confirmed),
        "confirmed_at": to_iso(row.confirmed_at),
        "todos": row.todos or [],
        "decisions": row.decisions or [],
        "source": row.source,
        "create_time": to_iso(row.create_time),
        "notice": AI_NOTICE if row.ai_summary else None,
    }
    return data if user.is_staff else _fields(data, _JOURNAL_FIELDS)


def list_communications(db: Session, user: AuthUser, student_id: int | None = None, application_id: int | None = None) -> dict:
    student = resolve_student(db, user, student_id)
    q = _communication_query(user, student)
    if application_id:
        q = q.where(StudentCommunicationRecord.application_id == application_id)
    rows = db.scalars(q.order_by(StudentCommunicationRecord.id.desc()).limit(300)).all()
    _access(db, user, student.id, "communications.view", "student_communication_record")
    db.commit()
    return {"items": [comm_to_dict(r, user) for r in rows]}


def create_communication(db: Session, user: AuthUser, data: dict) -> dict:
    student = resolve_student(db, user, data.get("student_id"))
    if not (user.is_staff or student.user_id == user.id or user.is_manager):
        raise ApiError("无权记录该学生沟通", code=4001, http_status=403)
    application_id = data.get("application_id")
    if application_id is not None:
        application = db.get(ApplicationProgress, application_id)
        if application is None or application.student_id != student.id:
            raise ApiError("关联的申请项目不存在", code=4001, http_status=400)
        application_id = application.id
    row = StudentCommunicationRecord(
        student_id=student.id,
        application_id=application_id,
        channel=str(data.get("channel") or "wechat"),
        title=str(data.get("title") or "").strip(),
        content=data.get("content"),
        occurred_at=_parse_dt(data.get("occurred_at")) or now(),
        recorded_by=user.id,
        participants=data.get("participants"),
        source="student" if user.id == student.user_id else "staff",
    )
    if not row.title:
        raise ApiError("缺少沟通标题", code=4001, http_status=400)
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_communication_record", row.id, "create", row.title, row.application_id)
    db.commit()
    db.refresh(row)
    return {"record": comm_to_dict(row, user)}


def _heuristic_summary(content: str) -> dict:
    lines = [x.strip() for x in str(content or "").replace("；", "\n").replace("。", "\n").splitlines() if x.strip()]
    todos = [ln for ln in lines if any(k in ln for k in ("待办", "需要", "提交", "截止", "预约", "补充", "确认"))][:6]
    decisions = [ln for ln in lines if any(k in ln for k in ("决定", "确定", "选择", "确认"))][:6]
    summary = "；".join(lines[:5])[:500]
    return {"summary": summary, "todos": todos, "decisions": decisions}


def _extract_json_obj(text: str) -> dict | None:
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def generate_communication_summary(db: Session, user: AuthUser, record_id: int) -> dict:
    _require_staff_user(user)
    row = db.get(StudentCommunicationRecord, record_id)
    if row is None:
        raise ApiError("沟通记录不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    prompt = (
        "你是留学服务助手。请基于下面的沟通记录整理纪要，输出严格 JSON："
        '{"summary":"不超过200字的事实摘要","todos":["待办1"],"decisions":["已决定事项1"]}。'
        "要求：只整理记录中已有信息，禁止编造经历/数据/承诺；不确定的内容标注“待确认”。"
        f"\n沟通主题：{row.title}\n沟通内容：{row.content or ''}"
    )
    fallback = _heuristic_summary(row.content or row.title)
    fallback_text = json.dumps(fallback, ensure_ascii=False)
    res = llm_invoke("qimei_communication_summary", prompt, fallback_text=fallback_text)
    parsed = _extract_json_obj(str(res.get("reply") or "")) or fallback
    summary = str(parsed.get("summary") or fallback.get("summary") or "")
    todos = parsed.get("todos") if isinstance(parsed.get("todos"), list) else []
    decisions = parsed.get("decisions") if isinstance(parsed.get("decisions"), list) else []
    # AI 触发的写库必须先过审计
    audit_write_or_raise(
        operator_id=user.id,
        target_table="student_communication_record",
        primary_model="StudentCommunicationRecord",
        payload={"id": row.id, "student_id": student.id, "summary": summary, "todos": todos, "decisions": decisions},
        action_type="ai_summary_generate",
    )
    row.ai_summary = summary
    row.todos = todos
    row.decisions = decisions
    row.ai_summary_confirmed = 0
    row.source = "ai"
    _operation(db, user, student.id, "student_communication_record", row.id, "ai_summary", summary[:200], row.application_id)
    db.commit()
    db.refresh(row)
    return {"record": comm_to_dict(row, user), "model_used": res.get("model_used"), "is_fallback": res.get("is_fallback")}


def confirm_communication_summary(db: Session, user: AuthUser, record_id: int, data: dict | None = None) -> dict:
    _require_staff_user(user)
    row = db.get(StudentCommunicationRecord, record_id)
    if row is None:
        raise ApiError("沟通记录不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    data = data or {}
    if "summary" in data:
        row.ai_summary = data.get("summary")
    if "todos" in data and isinstance(data.get("todos"), list):
        row.todos = data.get("todos")
    if "decisions" in data and isinstance(data.get("decisions"), list):
        row.decisions = data.get("decisions")
    row.ai_summary_confirmed = 1
    row.confirmed_by = user.id
    row.confirmed_at = now()
    _operation(db, user, student.id, "student_communication_record", row.id, "ai_summary_confirm", row.ai_summary[:200] if row.ai_summary else "", row.application_id)
    db.commit()
    db.refresh(row)
    return {"record": comm_to_dict(row, user)}


def extract_todos_to_tasks(db: Session, user: AuthUser, record_id: int) -> dict:
    """把已人工确认纪要中的待办转成任务草稿（AI 派生写入需审计）。"""
    _require_staff_user(user)
    row = db.get(StudentCommunicationRecord,record_id,with_for_update=True,populate_existing=True)
    if row is None:
        raise ApiError("沟通记录不存在", code=4001, http_status=404)
    if not row.ai_summary_confirmed:
        raise ApiError("请先人工核对并确认纪要，再生成待办", code=4001, http_status=400)
    student = _get_student(db, row.student_id)
    require_student_access(db, user, student)
    todos = [t for t in (row.todos or []) if isinstance(t, str) and t.strip()]
    audit_write_or_raise(
        operator_id=user.id,
        target_table="student_application_task",
        primary_model="StudentApplicationTask",
        payload={"student_id": student.id, "source_record_id": row.id, "titles": todos},
        action_type="ai_todo_extract",
    )
    created = []
    from hashlib import sha256
    for title in dict.fromkeys(t.strip() for t in todos[:10]):
        origin = f"minutes:{row.id}:" + sha256(title.encode()).hexdigest()[:40]
        if db.scalar(select(StudentApplicationTask.id).filter_by(student_id=student.id,origin_key=origin).with_for_update()):
            continue
        task = StudentApplicationTask(
            student_id=student.id,
            application_id=row.application_id,
            task_type="follow_up", origin_key=origin,
            title=title[:250],
            description=f"{_MINUTES_PREFIX}{row.id}《{row.title}》",
            owner_id=user.id,
            status="todo",
            priority="normal",
            student_visible=0,
            created_by=user.id,
        )
        db.add(task)
        db.flush()
        created.append(task)
    _operation(db, user, student.id, "student_application_task", None, "extract_from_communication", f"记录 #{row.id}，生成 {len(created)} 条", row.application_id)
    db.commit()
    return {"created": [task_to_dict(db, t, user) for t in created]}


# ============================================================
# 操作留痕 / 访问日志
# ============================================================
def list_operation_logs(db: Session, user: AuthUser, student_id: int | None = None, limit: int = 100) -> dict:
    _require_staff_user(user)
    q = select(StudentOperationLog)
    if student_id:
        student = _get_student(db, student_id)
        require_student_access(db, user, student)
        q = q.where(StudentOperationLog.student_id == student_id)
    else:
        ids = accessible_student_ids(db, user)
        q = q.where(StudentOperationLog.student_id.in_(ids or [-1]))
    rows = db.scalars(q.order_by(StudentOperationLog.id.desc()).limit(limit)).all()
    return {
        "items": [
            {
                "id": r.id, "student_id": r.student_id, "application_id": r.application_id,
                "target_table": r.target_table, "target_id": r.target_id, "action": r.action,
                "detail": r.detail, "operator_id": r.operator_id, "operator_name": r.operator_name,
                "create_time": to_iso(r.create_time),
            }
            for r in rows
        ]
    }


def list_access_logs(db: Session, user: AuthUser, limit: int = 100) -> dict:
    _require_staff_user(user)
    if not (user.is_manager or user.is_admin):
        # 非管理员仅可看与自己相关的访问日志
        rows = db.scalars(select(StudentAccessLog).where(StudentAccessLog.user_id == user.id).order_by(StudentAccessLog.id.desc()).limit(limit)).all()
    else:
        rows = db.scalars(select(StudentAccessLog).order_by(StudentAccessLog.id.desc()).limit(limit)).all()
    return {
        "items": [
            {
                "id": r.id, "user_id": r.user_id, "student_id": r.student_id, "action": r.action,
                "resource": r.resource, "result": r.result, "create_time": to_iso(r.create_time),
            }
            for r in rows
        ]
    }


# ============================================================
# 学生数字档案聚合（顾问流动交接 / 学生端只读+可确认）
# ============================================================
def get_archive(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    student = resolve_student(db, user, student_id)
    detail = db.scalar(select(StudentProfileDetail).where(StudentProfileDetail.student_id == student.id))
    from services.academic_service import score_rows
    scores = sorted(score_rows(db, student.id), key=lambda r: r["id"], reverse=True)
    team = db.scalars(select(StudentTeamMember).where(StudentTeamMember.student_id == student.id, StudentTeamMember.status == "active")).all()
    applications = db.scalars(select(ApplicationProgress).where(ApplicationProgress.student_id == student.id).order_by(ApplicationProgress.id.desc())).all()
    documents = db.scalars(select(StudentDocument).where(StudentDocument.student_id == student.id, StudentDocument.is_current == 1, StudentDocument.status != "ai_draft").order_by(StudentDocument.id.desc()).limit(100)).all()
    tasks = db.scalars(_task_query(user, student.id).where(
        StudentApplicationTask.status.in_(["todo", "in_progress"])
    ).order_by(StudentApplicationTask.due_at.asc(), StudentApplicationTask.id.desc()).limit(50)).all()
    materials = db.scalars(select(StudentMaterial).where(StudentMaterial.student_id == student.id, StudentMaterial.is_current == 1).order_by(StudentMaterial.id.desc()).limit(100)).all()
    communications = db.scalars(_communication_query(user, student).order_by(
        StudentCommunicationRecord.id.desc()
    ).limit(30)).all()
    offers = db.scalars(select(StudentOffer).where(StudentOffer.student_id == student.id).order_by(StudentOffer.id.desc()).limit(30)).all()
    from services import lifecycle_service, fee_service
    lifecycle = lifecycle_service.get_lifecycle_row(db, student.id)
    predeparture = db.scalars(select(StudentPreDepartureItem).where(StudentPreDepartureItem.student_id == student.id).order_by(StudentPreDepartureItem.id.desc()).limit(50)).all()
    student_user = db.get(SysUser, student.user_id) if student.user_id else None
    contact = getattr(student_user, "contact_info", None) if student_user else None
    fees = fee_service.fees_overview(db, student.id)
    data = {
        "generated_at": to_iso(now()),
        "student": {
            "id": student.id,
            "name": _student_display_name(db, student),
            "student_no": student.student_no,
            "school": student.school,
            "major": student.major,
            "grade": student.grade,
            "abroad_country": student.abroad_country,
            "class_teacher_id": student.class_teacher_id,
            "class_teacher_name": _user_name(db, student.class_teacher_id),
            "contact_info_masked": mask_contact(contact),
        },
        "profile": profile_to_dict(detail),
        "scores": [{key: row[key] for key in ("course_name", "score", "semester", "credit", "publication")}
                   for row in scores],
        "team": [team_to_dict(db, t) for t in team],
        "lifecycle": lifecycle_service.lifecycle_to_dict(db, lifecycle),
        "applications": [application_to_dict(db, a, user) for a in applications],
        "documents": [
            {"id": d.id, "doc_type": d.doc_type, "title": d.title, "version_no": d.version_no, "status": d.status, "ai_generated": bool(d.ai_generated), "student_confirmed": bool(d.student_confirmed), "update_time": to_iso(d.update_time)}
            for d in documents
        ],
        "tasks": [task_to_dict(db, t, user) for t in tasks],
        "materials": [material_to_dict(db, m) for m in materials],
        "communications": [comm_to_dict(c, user) for c in communications],
        "offers": [lifecycle_service.offer_to_dict(o) for o in offers],
        "predeparture": [lifecycle_service.predeparture_to_dict(p) for p in predeparture],
        "fees": fees,
    }
    if user.is_staff:
        psych_profile = db.scalar(select(StudentPsychProfile).where(StudentPsychProfile.student_id == student.id))
        data["psych_summary"] = {
            "risk_level": psych_profile.risk_level if psych_profile else None,
            "latest_emotion_tag": psych_profile.latest_emotion_tag if psych_profile else None,
        }
    else:
        data["team"] = [_fields(member, ("id", "user_name", "team_role", "team_role_label", "is_primary"))
                        for member in data["team"]]
        data["lifecycle"] = _fields(data["lifecycle"], ("current_stage", "current_stage_label", "stage_started_at"))
        data["profile"] = _fields(data["profile"], (
            "gpa", "language_scores", "academic_background", "experiences", "career_goal", "target_country",
            "target_major", "strengths", "weaknesses", "confirmed_by_student", "confirmed_at", "update_time",
        ))
    _access(db, user, student.id, "archive.view", "student_archive")
    _operation(db, user, student.id, "student_archive", student.id, "view")
    db.commit()
    return data


def ai_archive_summary(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    """AI 汇总学生背景/策略/历史决策/待办/风险（只读生成，不直接写库）。"""
    student = resolve_student(db, user, student_id)
    archive = get_archive(db, user, student.id)
    if user.is_student:
        # 学生摘要不使用交接提示词。模型输入与离线回退共用最小事实集，不传沟通原文。
        apps = [(a["target_school"], a["stage"]) for a in archive["applications"][:8]]
        pending = [t["title"] for t in archive["tasks"][:8]]
        text = (
            f"当前阶段：{archive['lifecycle'].get('current_stage_label') or '待确认'}。"
            f"目标专业：{archive['profile'].get('target_major') or '待确认'}。"
            f"申请进度：{'、'.join(f'{school}（{stage}）' for school, stage in apps) or '暂无申请'}。"
            f"近期待办：{'、'.join(pending) or '暂无待办'}。"
        )
        prompt = "请面向学生，仅按以下事实概述申请进度和近期待办。不要推测或补充信息。\n" + text
        res = llm_invoke("qimei_archive_summary", prompt, fallback_text=text)
        return {
            "student_id": student.id,
            "summary": res.get("reply") or text,
            "model_used": res.get("model_used"),
            "is_fallback": res.get("is_fallback"),
            "notice": AI_NOTICE,
        }
    text = (
        f"学生：{archive['student']['name']}；学校：{archive['student']['school'] or '未知'}；"
        f"专业：{archive['student']['major'] or '未知'}；目标国家：{archive['student']['abroad_country'] or '未知'}；"
        f"GPA：{archive['profile'].get('gpa') or '未提供'}；目标专业：{archive['profile'].get('target_major') or '未提供'}；"
        f"当前阶段：{archive['lifecycle'].get('current_stage_label') or '未知'}；"
        f"申请项目：{[(a.get('target_school'), a.get('target_major'), a.get('stage')) for a in archive['applications']][:8]}；"
        f"待办：{[t.get('title') for t in archive['tasks']][:8]}；"
        f"近期沟通：{[(c.get('title'), c.get('ai_summary') or c.get('content') or '')[:80] for c in archive['communications'][:5]]}"
    )
    prompt = (
        "你是留学服务团队的交接助手。请根据以下学生数字档案，输出结构化交接摘要（纯文本，中文）："
        "1) 学术与实践背景；2) 目标与申请策略/已做决策；3) 当前进度与待办；4) 风险提示与顾问流动交接注意事项。"
        "要求：仅使用提供的事实，不编造；不确定信息标注“待确认”；不要承诺录取结果。\n" + text
    )
    res = llm_invoke("qimei_archive_summary", prompt, fallback_text=text)
    return {
        "student_id": student.id,
        "summary": res.get("reply"),
        "model_used": res.get("model_used"),
        "is_fallback": res.get("is_fallback"),
        "notice": AI_NOTICE + " 管理员如将摘要写入交接包需经人工确认。",
    }


# ============================================================
# 监护人授权范围（学生可管理）
# ============================================================
def _guardian_permissions(row: StudentGuardianAuthorization) -> dict:
    return {
        "visible_scopes": guardian_scopes(row),
        "can_confirm_documents": can_confirm_documents(row),
        "state": guardian_state(row),
        "status": row.status,
        "scope": row.scope,
    }


def list_guardian_authorizations(db: Session, user: AuthUser) -> dict:
    if not user.is_student:
        raise ApiError("仅学生本人可查看自己的授权列表", code=4001, http_status=403)
    student = require_own_student(db, user)
    rows = db.scalars(select(StudentGuardianAuthorization).where(
        StudentGuardianAuthorization.student_id == student.id
    ).order_by(StudentGuardianAuthorization.id.desc()))
    items = []
    seen = set()
    for row in rows:
        permissions = _guardian_permissions(row)
        if row.guardian_user_id in seen and permissions["state"] not in ("revoked", "expired"):
            permissions.update(state="superseded", visible_scopes=[], can_confirm_documents=False)
        seen.add(row.guardian_user_id)
        items.append({
            "id": row.id, "guardian_user_id": row.guardian_user_id,
            "guardian_name": _user_name(db, row.guardian_user_id),
            "relation": row.relation, "authorized_at": to_iso(row.authorized_at),
            "expires_at": to_iso(row.expires_at), **permissions,
        })
    labels = {"progress":"进度", "documents":"文书", "tasks":"待办", "materials":"材料",
              "applications":"申请", "communications":"沟通纪要", "offers":"录取",
              "predeparture":"行前准备", "fees":"账单"}
    options = [{"scope": k, "label": labels[k], "enabled": True, "reason": None}
               for k in GUARDIAN_SCOPES]
    for scope, label in (("internal_logs","内部日志"), ("quality_metrics","管理质量指标"),
                         ("chat_history","私人对话"), ("psych_records","关怀记录")):
        options.append({"scope": scope, "label": label, "enabled": False,
                        "reason": "仅本人或授权工作人员可访问，不提供监护人共享"})
    return {"items": items, "supported_scopes": sorted(GUARDIAN_SCOPES),
            "scope_options": options, "student_entries": {
                "events": "/api/qimei/workspace/logs", "feedback": "/api/qimei/fees/satisfaction",
                "guardians": "/api/qimei/workspace/guardians"}}


def update_guardian_scope(db: Session, user: AuthUser, auth_id: int, data: dict) -> dict:
    from services.progress_service import reconcile_guardian_pending

    row = db.scalar(select(StudentGuardianAuthorization).where(
        StudentGuardianAuthorization.id == auth_id
    ).with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ApiError("授权记录不存在", code=4001, http_status=404)
    student = _get_student(db, row.student_id)
    if not (user.is_student and student.user_id == user.id or user.is_manager):
        raise ApiError("无权修改该授权", code=4001, http_status=403)
    if guardian_state(row) in ("expired", "revoked"):
        raise ApiError("授权已失效，不能修改或重新激活", code=4001, http_status=409)
    newer = db.scalar(select(StudentGuardianAuthorization.id).where(
        StudentGuardianAuthorization.student_id == row.student_id,
        StudentGuardianAuthorization.guardian_user_id == row.guardian_user_id,
        StudentGuardianAuthorization.id > row.id,
    ).limit(1))
    if newer is not None:
        raise ApiError("该关系已有更新记录，请刷新授权列表", code=4001, http_status=409)
    if data == {"status": "revoked"}:
        row.status = "revoked"
        row.scope = "read"
    else:
        if not data or data.keys() - {"visible_scopes", "can_confirm_documents"}:
            raise ApiError("仅支持调整范围、会签权限或单独撤销", code=4001, http_status=400)
        scopes = data.get("visible_scopes", guardian_scopes(row))
        if not isinstance(scopes, list) or any(k not in GUARDIAN_SCOPES for k in scopes):
            raise ApiError("授权范围必须是有效范围的数组", code=4001, http_status=400)
        sign = data.get("can_confirm_documents", can_confirm_documents(row) and "documents" in scopes)
        if not isinstance(sign, bool) or (sign and "documents" not in scopes):
            raise ApiError("会签权限必须是布尔值，开启会签还需授权文书查看", code=4001, http_status=400)
        if scopes and not is_guardian_account(db, row.guardian_user_id):
            raise ApiError("请先核对监护人账号", code=4001, http_status=400)
        row.visible_scopes = list(dict.fromkeys(scopes))
        row.scope = "read_confirm" if sign else "read"
    db.flush()
    reopened = reconcile_guardian_pending(db, student.id)
    permissions = _guardian_permissions(row)
    _operation(db, user, student.id, "student_guardian_authorization", row.id, "update_scope", str(permissions))
    db.commit()
    return {**permissions, "reopened_documents": reopened}

def complete_own(db,user,key,data,departure=False):
    from models import StudentPreDepartureItem
    student=require_own_student(db,user)
    model=StudentPreDepartureItem if departure else StudentApplicationTask
    row=db.get(model,key,with_for_update=True,populate_existing=True)
    if (not row or row.student_id != student.id or
            (departure and not (row.source or "").startswith("offer:")) or
            (not departure and (not _public_task(row) or row.owner_id != user.id))):
        raise ApiError("仅本人可处理分配给自己的事项",http_status=403)
    if row.status != "done":
        if row.status not in ("pending","todo","in_progress"):
            raise ApiError("当前事项不可完成",http_status=409)
        if not departure:
            if row.task_type == "material" and not db.scalar(select(StudentMaterial.id).filter_by(
                    task_id=key,student_id=student.id,application_id=row.application_id,is_current=1)
                    .where(StudentMaterial.verify_status != "issue")):
                raise ApiError("请先提交对应材料",http_status=409)
            row.result=str(data.get("result") or "")[:500]
        row.status,row.completed_at="done",now()
        _operation(db,user,student.id,model.__tablename__,key,"student_complete")
        db.commit()
    return {"id":key,"status":row.status,"completed_at":to_iso(row.completed_at)}
