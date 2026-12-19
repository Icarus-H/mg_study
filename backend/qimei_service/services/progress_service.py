"""进度追踪（M4-05）：文书审核/院校申请/签证办理进度、最近更新时间、卡点提示与顾问联系入口。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from clients import audit_write_or_raise, notify_send
from deps import (
    AuthUser, accessible_student_ids, can_access_student, can_confirm_documents,
    guardian_student_ids, is_guardian_account,
)
from exceptions import ApiError
from models import (
    AcademicDeadline,
    ApplicationProgress,
    StudentConsultantHandover,
    StudentDocument,
    StudentDocumentConfirmation,
    StudentGuardianAuthorization,
    StudentHighRiskAlert,
    StudentInfo,
    StudentProgressEvent,
    StudentProgressSlaLog,
    StudentPsychProfile,
    SysRole,
    SysUser,
)
from utils import now, today

STAGES = ["document_prep", "submitted", "under_review", "offer_received", "visa_processing", "enrolled"]
STAGE_LABELS = {
    "document_prep": "文书准备",
    "submitted": "已提交申请",
    "under_review": "院校审核中",
    "offer_received": "已获录取",
    "visa_processing": "签证办理中",
    "enrolled": "已入学",
}
STUCK_DAYS = 14


def _handler_info(db: Session, handler_id: int | None) -> dict[str, Any] | None:
    if not handler_id:
        return None
    user = db.get(SysUser, handler_id)
    if user is None:
        return None
    return {
        "id": user.id,
        "name": user.real_name,
        "department": user.department,
        "contact_info": user.contact_info,
    }


def stuck_flags(p: ApplicationProgress) -> list[str]:
    flags: list[str] = []
    if p.stage != "enrolled":
        if p.deadline and p.deadline < today():
            flags.append(f"已超过预计完成时间（{p.deadline.isoformat()}），当前仍处于“{STAGE_LABELS.get(p.stage, p.stage)}”")
        updated = p.update_time or p.create_time
        if updated and now() - updated > timedelta(days=STUCK_DAYS):
            days = (now() - updated).days
            flags.append(f"已 {days} 天未更新进展，建议联系顾问确认是否卡壳")
        if not (p.next_action or "").strip():
            flags.append("尚未明确下一步行动，建议向顾问确认需要准备的材料")
    return flags


SLA_LABELS = {"ok": "正常", "warning": "即将超时", "overdue": "已超时"}
SLA_OVERDUE_EXTRA_DAYS = 3
DOC_TYPE_LABELS = {
    "personal_statement": "个人陈述",
    "resume": "简历",
    "recommendation": "推荐信",
    "translation": "翻译件",
    "other": "其他材料",
}
DOC_STATUS_LABELS = {
    "pending_student": "待学生确认",
    "pending_guardian": "待家长确认",
    "confirmed": "已确认",
    "rejected": "已退回",
}
HANDOVER_STATUS_LABELS = {"pending": "待接收", "accepted": "已接收", "cancelled": "已取消"}


def compute_sla(p: ApplicationProgress, current: datetime | None = None) -> dict[str, Any]:
    """节点 SLA：以最近更新时间为起点，达到 SLA 天数预警，超出 3 天升级为超时。"""
    current = current or now()
    sla = int(getattr(p, "sla_days", None) or 7)
    if p.stage == "enrolled":
        return {
            "sla_days": sla,
            "elapsed_days": 0,
            "sla_level": "ok",
            "sla_label": "已完成",
            "sla_remaining_days": sla,
        }
    updated = p.update_time or p.create_time or current
    elapsed = max(0, (current.date() - updated.date()).days)
    if elapsed >= sla + SLA_OVERDUE_EXTRA_DAYS:
        level = "overdue"
    elif elapsed >= sla:
        level = "warning"
    else:
        level = "ok"
    return {
        "sla_days": sla,
        "elapsed_days": elapsed,
        "sla_level": level,
        "sla_label": SLA_LABELS[level],
        "sla_remaining_days": max(0, sla - elapsed),
    }


def event_to_dict(e: StudentProgressEvent) -> dict[str, Any]:
    return {
        "id": e.id,
        "progress_id": e.progress_id,
        "student_id": e.student_id,
        "event_type": e.event_type,
        "title": e.title,
        "detail": e.detail,
        "stage": e.stage,
        "stage_label": STAGE_LABELS.get(e.stage, e.stage) if e.stage else None,
        "evidence": e.evidence or [],
        "operator_id": e.operator_id,
        "operator_name": e.operator_name,
        "create_time": e.create_time.isoformat(sep=" ") if e.create_time else None,
    }


def list_progress_events(db: Session, progress_id: int, limit: int = 30) -> list[StudentProgressEvent]:
    rows = db.scalars(
        select(StudentProgressEvent)
        .where(StudentProgressEvent.progress_id == progress_id)
        .order_by(StudentProgressEvent.id.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


def _add_progress_event(
    db: Session,
    p: ApplicationProgress,
    user: AuthUser,
    event_type: str,
    title: str,
    *,
    detail: str | None = None,
    evidence: list | None = None,
    stage: str | None = None,
) -> StudentProgressEvent:
    row = StudentProgressEvent(
        progress_id=p.id,
        student_id=p.student_id,
        event_type=event_type,
        title=title[:255],
        detail=detail,
        stage=stage or p.stage,
        evidence=evidence or [],
        operator_id=user.id,
        operator_name=user.real_name or user.username,
    )
    db.add(row)
    db.flush()
    return row


def progress_to_dict(db: Session, p: ApplicationProgress, *, guardian: bool = False) -> dict[str, Any]:
    events = [event_to_dict(e) for e in list_progress_events(db, p.id) if e.student_id == p.student_id]
    if guardian:
        # 进度查看权不包含原始邮件、文书或回执附件。
        for event in events:
            event.pop("evidence", None)
            event.pop("operator_id", None)
    updated = p.update_time or p.create_time
    flags = stuck_flags(p)
    sla = compute_sla(p)
    return {
        "id": p.id,
        "student_id": p.student_id,
        "target_school": p.target_school,
        "target_major": p.target_major,
        "stage": p.stage,
        "stage_label": STAGE_LABELS.get(p.stage, p.stage),
        "stage_index": STAGES.index(p.stage) + 1 if p.stage in STAGES else None,
        "stage_total": len(STAGES),
        "progress_detail": p.progress_detail,
        "deadline": p.deadline.isoformat() if p.deadline else None,
        "next_action": p.next_action,
        "handler": _handler_info(db, p.handler_id),
        "last_updated": updated.isoformat(sep=" ") if updated else None,
        "create_time": p.create_time.isoformat(sep=" ") if p.create_time else None,
        "sla_days": sla["sla_days"],
        "elapsed_days": sla["elapsed_days"],
        "sla_level": sla["sla_level"],
        "sla_label": sla["sla_label"],
        "sla_remaining_days": sla["sla_remaining_days"],
        "is_stuck": bool(flags),
        "stuck_tips": flags,
        "events": events,
        "data_source": "申请进度库（qimei 维护，最新更新时间与 CRM/申请系统同步）",
    }


def list_student_progress(db: Session, student: StudentInfo) -> list[ApplicationProgress]:
    return list(
        db.scalars(
            select(ApplicationProgress)
            .where(ApplicationProgress.student_id == student.id)
            .order_by(ApplicationProgress.id.desc())
        ).all()
    )


def list_progress(
    db: Session, user: AuthUser, *, student_id: int | None = None
) -> dict[str, Any]:
    if user.is_student:
        student = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if student is None:
            raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
        rows = list_student_progress(db, student)
    elif user.is_guardian:
        ids = guardian_student_ids(db, user.id, "progress")
        if student_id is not None:
            if student_id not in ids:
                raise ApiError("未获申请进度查看授权", code=4001, http_status=403)
            ids = [student_id]
        rows = db.scalars(select(ApplicationProgress).where(
            ApplicationProgress.student_id.in_(ids)
        ).order_by(ApplicationProgress.id.desc())).all()
    else:
        accessible = accessible_student_ids(db, user)
        stmt = select(ApplicationProgress)
        if student_id is not None:
            student = db.get(StudentInfo, student_id)
            if student is None:
                raise ApiError("学生不存在", code=4001, http_status=404)
            if not can_access_student(db, user, student):
                raise ApiError("无权访问该学生数据", code=4001, http_status=403)
            stmt = stmt.where(ApplicationProgress.student_id == student.id)
        elif accessible:
            stmt = stmt.where(ApplicationProgress.student_id.in_(accessible))
        else:
            stmt = stmt.where(ApplicationProgress.student_id.in_([-1]))
        rows = list(db.scalars(stmt.order_by(ApplicationProgress.id.desc())).all())
    items = [progress_to_dict(db, p, guardian=user.is_guardian) for p in rows]
    stage_counts: dict[str, int] = {}
    name_cache: dict[int, str] = {}
    for item in items:
        stage_counts[item["stage_label"]] = stage_counts.get(item["stage_label"], 0) + 1
        sid = item["student_id"]
        if sid not in name_cache:
            s = db.get(StudentInfo, sid)
            u = db.get(SysUser, s.user_id) if s else None
            name_cache[sid] = u.real_name if u else ""
        item["student_name"] = name_cache[sid]
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "stuck": sum(1 for i in items if i["is_stuck"]),
            "stage_counts": stage_counts,
        },
    }


def _access_for_write(db: Session, user: AuthUser, student: StudentInfo) -> None:
    if not can_access_student(db, user, student):
        raise ApiError("无权维护该学生的申请进度", code=4001, http_status=403)


def create_progress(db: Session, user: AuthUser, data: dict[str, Any]) -> dict[str, Any]:
    student_id = data.get("student_id")
    if student_id is None:
        raise ApiError("缺少 student_id", code=4001, http_status=400)
    student = db.get(StudentInfo, int(student_id))
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    _access_for_write(db, user, student)
    target_school = (data.get("target_school") or "").strip()
    if not target_school:
        raise ApiError("target_school 不能为空", code=4001, http_status=400)
    stage = data.get("stage", "document_prep")
    if stage not in STAGES:
        raise ApiError("stage 不合法", code=4001, http_status=400)
    deadline = data.get("deadline")
    if isinstance(deadline, str):
        try:
            deadline = today().fromisoformat(deadline[:10])
        except ValueError as exc:
            raise ApiError("deadline 格式应为 YYYY-MM-DD", code=4001, http_status=400) from exc
    audit_write_or_raise(
        user.id,
        "application_progress",
        "ApplicationProgress",
        {"student_id": student.id, "target_school": target_school, "stage": stage},
    )
    p = ApplicationProgress(
        student_id=student.id,
        target_school=target_school,
        target_major=data.get("target_major"),
        stage=stage,
        progress_detail=data.get("progress_detail"),
        deadline=deadline,
        next_action=data.get("next_action"),
        handler_id=data.get("handler_id") or user.id,
    )
    if data.get("sla_days") is not None:
        p.sla_days = max(1, min(int(data.get("sla_days") or 7), 365))
    db.add(p)
    db.flush()
    _add_progress_event(
        db,
        p,
        user,
        "created",
        f"创建申请进度：{target_school}",
        detail=f"当前阶段：{STAGE_LABELS.get(stage, stage)}"
        + (f"；下一步：{p.next_action}" if p.next_action else ""),
        evidence=data.get("evidence") or [],
        stage=stage,
    )
    notify_send(
        db,
        user_id=student.user_id,
        notification_type="progress_update",
        title=f"申请进度更新：{target_school}",
        content=(
            f"你的申请进度已更新：{target_school} 当前处于“{STAGE_LABELS.get(stage, stage)}”。"
            + (f"下一步：{p.next_action}。" if p.next_action else "")
        ),
        target_url="/qimei/?view=progress",
        channels=["system"],
        related_type="application_progress",
        related_id=p.id,
    )
    db.commit()
    db.refresh(p)
    return progress_to_dict(db, p)


def update_progress(
    db: Session, user: AuthUser, progress_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    p = db.get(ApplicationProgress, progress_id)
    if p is None:
        raise ApiError("进度记录不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, p.student_id)
    if student is None:
        raise ApiError("进度关联的学生不存在", code=4001, http_status=404)
    _access_for_write(db, user, student)
    changed: list[str] = []
    if data.get("target_school") is not None:
        val = str(data["target_school"]).strip()
        if not val:
            raise ApiError("target_school 不能为空", code=4001, http_status=400)
        p.target_school = val
        changed.append("目标院校")
    if data.get("target_major") is not None:
        p.target_major = data["target_major"]
        changed.append("目标专业")
    if data.get("stage") is not None:
        if data["stage"] not in STAGES:
            raise ApiError("stage 不合法", code=4001, http_status=400)
        p.stage = data["stage"]
        changed.append("当前阶段")
    if data.get("progress_detail") is not None:
        p.progress_detail = data["progress_detail"]
        changed.append("进度说明")
    if data.get("deadline") is not None:
        try:
            p.deadline = today().fromisoformat(str(data["deadline"])[:10])
        except ValueError as exc:
            raise ApiError("deadline 格式应为 YYYY-MM-DD", code=4001, http_status=400) from exc
        changed.append("预计完成时间")
    if data.get("next_action") is not None:
        p.next_action = data["next_action"]
        changed.append("下一步行动")
    if data.get("handler_id") is not None:
        p.handler_id = data["handler_id"]
        changed.append("负责顾问")
    if data.get("sla_days") is not None:
        p.sla_days = max(1, min(int(data["sla_days"]), 365))
    audit_write_or_raise(
        user.id,
        "application_progress",
        "ApplicationProgress",
        {"progress_id": p.id, "changes": changed, "stage": p.stage},
    )
    p.update_time = now()
    db.add(p)
    evidence = data.get("evidence") or []
    if changed or evidence or data.get("event_title"):
        event_title = str(data.get("event_title") or f"进度更新：{p.target_school}")
        _add_progress_event(
            db,
            p,
            user,
            "stage_change" if "当前阶段" in changed else "update",
            event_title,
            detail=str(data.get("event_detail") or (f"变更：{'、'.join(changed)}" if changed else p.progress_detail or "")),
            evidence=evidence,
            stage=p.stage,
        )
    notify_send(
        db,
        user_id=student.user_id,
        notification_type="progress_update",
        title=f"申请进度更新：{p.target_school}",
        content=(
            f"你的申请进度已更新（{'、'.join(changed) or '信息'}）：当前处于“{STAGE_LABELS.get(p.stage, p.stage)}”。"
            + (f"下一步：{p.next_action}。" if p.next_action else "")
            + " 如对进度有疑问，可在进度页面联系负责顾问。"
        ),
        target_url="/qimei/?view=progress",
        channels=["system"],
        related_type="application_progress",
        related_id=p.id,
    )
    db.commit()
    db.refresh(p)
    return progress_to_dict(db, p)


# ============================================================
# P0 阳光服务链：时间轴事件 / SLA 超时预警 / 文书版本确认 / 顾问数字交接包
# ============================================================
def _student_for_access(db: Session, user: AuthUser, student_id: int) -> StudentInfo:
    """学生仅本人；工作人员按 can_access_student；监护人必须单独授权。"""
    student = db.get(StudentInfo, int(student_id))
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    if user.is_student:
        if student.user_id != user.id:
            raise ApiError("学生仅可访问本人数据", code=4001, http_status=403)
        return student
    if user.is_staff:
        if not can_access_student(db, user, student):
            raise ApiError("无权访问该学生数据", code=4001, http_status=403)
        return student
    raise ApiError("无权访问该学生数据", code=4001, http_status=403)


def _student_name(db: Session, student_id: int) -> str:
    student = db.get(StudentInfo, student_id)
    if student is None:
        return ""
    u = db.get(SysUser, student.user_id)
    return u.real_name if u else ""


def add_progress_event(
    db: Session, user: AuthUser, progress_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    p = db.get(ApplicationProgress, progress_id)
    if p is None:
        raise ApiError("进度记录不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, p.student_id)
    if student is None:
        raise ApiError("进度关联的学生不存在", code=4001, http_status=404)
    _access_for_write(db, user, student)
    title = str(data.get("title") or "").strip()
    if not title:
        raise ApiError("title 不能为空", code=4001, http_status=400)
    event_type = str(data.get("event_type") or "update")
    stage = data.get("stage")
    if stage is not None:
        if stage not in STAGES:
            raise ApiError("stage 不合法", code=4001, http_status=400)
        p.stage = stage
    evidence = data.get("evidence") or []
    if not isinstance(evidence, list):
        evidence = []
    row = _add_progress_event(
        db,
        p,
        user,
        event_type,
        title,
        detail=data.get("detail") or p.progress_detail,
        evidence=evidence,
        stage=p.stage,
    )
    p.update_time = now()
    db.add(p)
    audit_write_or_raise(
        user.id,
        "application_progress",
        "StudentProgressEvent",
        {"progress_id": p.id, "event_type": event_type, "title": title},
    )
    db.commit()
    db.refresh(row)
    db.refresh(p)
    return {"event": event_to_dict(row), "progress": progress_to_dict(db, p)}


def list_sla_alerts(db: Session, user: AuthUser, *, level: str | None = None) -> dict[str, Any]:
    """SLA 超时预警列表（工作人员）：基于最近推进时间自动计算，未闭环节点才会出现。"""
    if not user.is_staff:
        raise ApiError("仅工作人员可访问该接口", code=4001, http_status=403)
    accessible = accessible_student_ids(db, user)
    if not accessible:
        return {"items": [], "summary": {"total": 0, "warning": 0, "overdue": 0}}
    rows = db.scalars(
        select(ApplicationProgress)
        .where(
            ApplicationProgress.stage != "enrolled",
            ApplicationProgress.student_id.in_(accessible),
        )
        .order_by(ApplicationProgress.update_time.asc())
    ).all()
    items: list[dict[str, Any]] = []
    for p in rows:
        sla = compute_sla(p)
        if sla["sla_level"] == "ok":
            continue
        if level and sla["sla_level"] != level:
            continue
        items.append(
            {
                "progress_id": p.id,
                "student_id": p.student_id,
                "student_name": _student_name(db, p.student_id),
                "target_school": p.target_school,
                "target_major": p.target_major,
                "stage": p.stage,
                "stage_label": STAGE_LABELS.get(p.stage, p.stage),
                "handler": _handler_info(db, p.handler_id),
                "last_updated": (p.update_time or p.create_time).isoformat(sep=" ")
                if (p.update_time or p.create_time)
                else None,
                "deadline": p.deadline.isoformat() if p.deadline else None,
                **sla,
            }
        )
    items.sort(key=lambda i: (0 if i["sla_level"] == "overdue" else 1, -i["elapsed_days"]))
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "warning": sum(1 for i in items if i["sla_level"] == "warning"),
            "overdue": sum(1 for i in items if i["sla_level"] == "overdue"),
        },
    }


def scan_progress_sla(db: Session, *, current: datetime | None = None) -> dict[str, Any]:
    """定时扫描 SLA 超时并通知负责顾问/班主任（同一节点+级别+天只通知一次）。"""
    current = current or now()
    day = current.date()
    rows = db.scalars(
        select(ApplicationProgress).where(ApplicationProgress.stage != "enrolled")
    ).all()
    alerts = 0
    sent = 0
    for p in rows:
        sla = compute_sla(p, current)
        level = sla["sla_level"]
        if level == "ok":
            continue
        exists = db.scalar(
            select(StudentProgressSlaLog.id)
            .where(
                StudentProgressSlaLog.progress_id == p.id,
                StudentProgressSlaLog.level == level,
                StudentProgressSlaLog.sent_date == day,
            )
            .limit(1)
        )
        if exists is not None:
            continue
        student = db.get(StudentInfo, p.student_id)
        reason = (
            f"节点「{STAGE_LABELS.get(p.stage, p.stage)}」已 {sla['elapsed_days']} 天未推进"
            f"（SLA {sla['sla_days']} 天），目标院校：{p.target_school}"
        )
        db.add(
            StudentProgressSlaLog(
                progress_id=p.id,
                student_id=p.student_id,
                level=level,
                reason=reason,
                sent_date=day,
            )
        )
        recipients = {
            uid
            for uid in (
                p.handler_id,
                student.class_teacher_id if student is not None else None,
            )
            if uid
        }
        prefix = "SLA 超时升级" if level == "overdue" else "SLA 即将超时提醒"
        for uid in recipients:
            res = notify_send(
                db,
                user_id=uid,
                notification_type="progress_sla",
                title=f"{prefix}：{p.target_school}",
                content=f"{reason}。请尽快更新进度或填写时间轴事件；如已卡壳请及时升级处理。",
                target_url="/qimei/?view=progress",
                channels=["system"],
                related_type="application_progress",
                related_id=p.id,
            )
            if res.get("send_status") == "sent":
                sent += 1
        alerts += 1
    if alerts or sent:
        db.commit()
    return {"scanned": len(rows), "alerts": alerts, "sent": sent}


# ---------------- 文书版本库与确认 ----------------
def _document_signers(db: Session, student_id: int, current=None) -> list[StudentGuardianAuthorization]:
    # 与授权变更按相同顺序锁定，防止并发撤回后仍使用旧授权确认。
    rows = db.scalars(select(StudentGuardianAuthorization).where(
        StudentGuardianAuthorization.student_id == student_id,
    ).order_by(StudentGuardianAuthorization.id.desc()).with_for_update().execution_options(populate_existing=True))
    latest = {}
    for row in rows:
        latest.setdefault(row.guardian_user_id, row)
    return [row for row in latest.values()
            if can_confirm_documents(row, current) and is_guardian_account(db, row.guardian_user_id)]


def reconcile_guardian_pending(db: Session, student_id: int, current=None) -> int:
    """最后一位会签人失效后退回学生复核，保留原确认历史，由调用方提交。"""
    if _document_signers(db, student_id, current):
        return 0
    docs = db.scalars(select(StudentDocument).where(
        StudentDocument.student_id == student_id, StudentDocument.is_current == 1,
        StudentDocument.status == "pending_guardian",
    ).with_for_update().execution_options(populate_existing=True)).all()
    for doc in docs:
        doc.status = "pending_student"
        doc.student_confirmed = 0
        doc.student_confirmed_at = None
        doc.student_comment = None
        doc.update_time = now()
    return len(docs)


def scan_guardian_pending(db: Session, current=None) -> dict:
    ids = db.scalars(select(StudentDocument.student_id).where(
        StudentDocument.status == "pending_guardian", StudentDocument.is_current == 1,
    ).distinct().order_by(StudentDocument.student_id)).all()
    reopened = sum(reconcile_guardian_pending(db, sid, current) for sid in ids)
    db.commit()
    return {"reopened": reopened}


def _comparison(db, row):
    from difflib import SequenceMatcher
    result = {"changes": [], "available": False}
    if not row.previous_id or row.status == "ai_draft":
        return result
    previous = db.get(StudentDocument, row.previous_id)
    if (not previous or previous.student_id != row.student_id or previous.doc_type != row.doc_type
            or previous.status == "ai_draft" or previous.version_no >= row.version_no):
        return result
    result.update(previous_version=previous.version_no, attachment_changed=previous.file_url != row.file_url)
    left, right = previous.content or "", row.content or ""
    if not (left or right) or len(left) + len(right) > 100000:
        result["reason"] = "仅附件或正文过长，请核对原件"
        return result
    a, b = left.splitlines(), right.splitlines()
    result["available"] = True
    for action, i, j, k, end in SequenceMatcher(None, a, b).get_opcodes():
        if action != "equal":
            result["changes"].append({"action":action, "old_line":i+1, "new_line":k+1,
                                      "before":a[i:j], "after":b[k:end]})
    return result


def doc_to_dict(db: Session, row: StudentDocument) -> dict[str, Any]:
    uploader = db.get(SysUser, row.uploaded_by) if row.uploaded_by else None
    confs = db.scalars(
        select(StudentDocumentConfirmation)
        .where(StudentDocumentConfirmation.document_id == row.id)
        .order_by(StudentDocumentConfirmation.id)
    ).all()
    return {
        "id": row.id,
        "student_id": row.student_id,
        "student_name": _student_name(db, row.student_id),
        "doc_type": row.doc_type,
        "doc_type_label": DOC_TYPE_LABELS.get(row.doc_type, row.doc_type),
        "title": row.title,
        "version_no": row.version_no,
        "content": row.content,
        "file_url": row.file_url,
        "change_note": row.change_note,
        "generation_source": "ai" if row.ai_generated else "manual",
        "published": row.status != "ai_draft",
        "comparison": _comparison(db, row),
        "previous_id": row.previous_id,
        "is_current": bool(row.is_current),
        "status": row.status,
        "status_label": DOC_STATUS_LABELS.get(row.status, row.status),
        "student_confirmed": bool(row.student_confirmed),
        "student_confirmed_at": row.student_confirmed_at.isoformat(sep=" ")
        if row.student_confirmed_at
        else None,
        "student_comment": row.student_comment,
        "guardian_confirmed": bool(row.guardian_confirmed),
        "guardian_confirmed_at": row.guardian_confirmed_at.isoformat(sep=" ")
        if row.guardian_confirmed_at
        else None,
        "guardian_comment": row.guardian_comment,
        "rejected_by_role": row.rejected_by_role,
        "reject_reason": row.reject_reason,
        "uploaded_by": row.uploaded_by,
        "uploaded_by_name": (uploader.real_name or uploader.username) if uploader else None,
        "create_time": row.create_time.isoformat(sep=" ") if row.create_time else None,
        "update_time": row.update_time.isoformat(sep=" ") if row.update_time else None,
        "confirmations": [
            {
                "id": c.id,
                "confirmer_role": c.confirmer_role,
                "status": c.status,
                "comment": c.comment,
                "create_time": c.create_time.isoformat(sep=" ") if c.create_time else None,
            }
            for c in confs
        ],
    }


def list_documents(
    db: Session,
    user: AuthUser,
    *,
    student_id: int | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    if user.is_student:
        student = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if student is None:
            raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
        ids = [student.id]
    elif user.is_guardian:
        ids = guardian_student_ids(db, user.id, "documents")
        if student_id is not None:
            if student_id not in ids:
                raise ApiError("未获文书查看授权", code=4001, http_status=403)
            ids = [student_id]
    else:
        if student_id is not None:
            _student_for_access(db, user, int(student_id))
            ids = [int(student_id)]
        else:
            ids = accessible_student_ids(db, user)
    if not ids:
        return {"items": [], "total": 0}
    stmt = (
        select(StudentDocument)
        .where(StudentDocument.student_id.in_(ids), StudentDocument.is_current == 1)
        .order_by(StudentDocument.id.desc())
    )
    if user.is_student or user.is_guardian:
        stmt = stmt.where(StudentDocument.status != "ai_draft")
    if status:
        stmt = stmt.where(StudentDocument.status == status)
    rows = db.scalars(stmt).all()
    items = [doc_to_dict(db, r) for r in rows]
    return {"items": items, "total": len(items)}


def create_document(db: Session, user: AuthUser, data: dict[str, Any]) -> dict[str, Any]:
    if not user.is_staff:
        raise ApiError("仅工作人员可上传/修改文书", code=4001, http_status=403)
    student_id = data.get("student_id")
    title = str(data.get("title") or "").strip()
    if not student_id or not title:
        raise ApiError("student_id 与 title 不能为空", code=4001, http_status=400)
    student = _student_for_access(db, user, int(student_id))
    doc_type = str(data.get("doc_type") or "other")
    if doc_type not in DOC_TYPE_LABELS:
        doc_type = "other"
    prev: StudentDocument | None = None
    if data.get("previous_id"):
        prev = db.get(StudentDocument, int(data["previous_id"]))
        if prev is None or prev.student_id != student.id:
            raise ApiError("上一版本文书不存在", code=4001, http_status=404)
    if prev is None:
        prev = db.scalar(
            select(StudentDocument)
            .where(
                StudentDocument.student_id == student.id,
                StudentDocument.doc_type == doc_type,
                StudentDocument.title == title,
                StudentDocument.is_current == 1,
            )
            .order_by(StudentDocument.id.desc())
            .limit(1)
        )
    version_no = (prev.version_no + 1) if prev else 1
    if prev is not None:
        prev.is_current = 0
        db.add(prev)
    row = StudentDocument(
        student_id=student.id,
        doc_type=doc_type,
        title=title,
        version_no=version_no,
        content=data.get("content"),
        file_url=data.get("file_url"),
        change_note=data.get("change_note"),
        previous_id=prev.id if prev else None,
        is_current=1,
        status="pending_student",
        student_confirmed=0,
        guardian_confirmed=0,
        uploaded_by=user.id,
    )
    db.add(row)
    db.flush()
    audit_write_or_raise(
        user.id,
        "student_document",
        "StudentDocument",
        {"document_id": row.id, "student_id": student.id, "title": title, "version_no": version_no},
    )
    notify_send(
        db,
        user_id=student.user_id,
        notification_type="document_pending",
        title=f"新文书待确认：{title}（v{version_no}）",
        content=(
            f"老师已上传「{title}」第 {version_no} 版，请查看内容并确认或退回修改。"
            + (f" 修改说明：{row.change_note}" if row.change_note else "")
        ),
        target_url="/qimei/?view=progress",
        channels=["system"],
        related_type="student_document",
        related_id=row.id,
    )
    db.commit()
    db.refresh(row)
    return doc_to_dict(db, row)


def _notify_doc_staff(db: Session, doc: StudentDocument, student: StudentInfo, title: str, content: str) -> None:
    recipients = {uid for uid in (doc.uploaded_by, student.class_teacher_id) if uid}
    for uid in recipients:
        notify_send(
            db,
            user_id=uid,
            notification_type="document_status",
            title=title,
            content=content,
            target_url="/qimei/?view=progress",
            channels=["system"],
            related_type="student_document",
            related_id=doc.id,
        )


def confirm_document(
    db: Session,
    user: AuthUser,
    doc_id: int,
    *,
    action: str,
    comment: str | None = None,
) -> dict[str, Any]:
    student_id = db.scalar(select(StudentDocument.student_id).where(StudentDocument.id == doc_id))
    if student_id is None:
        raise ApiError("文书不存在", code=4001, http_status=404)
    guardians = _document_signers(db, student_id)
    doc = db.scalar(select(StudentDocument).where(
        StudentDocument.id == doc_id, StudentDocument.student_id == student_id,
    ).with_for_update().execution_options(populate_existing=True))
    if doc is None:
        raise ApiError("文书不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, doc.student_id)
    if student is None:
        raise ApiError("文书关联的学生不存在", code=4001, http_status=404)
    if user.is_student:
        if student.user_id != user.id:
            raise ApiError("学生仅可确认本人文书", code=4001, http_status=403)
        role = "student"
    elif user.is_guardian and any(g.guardian_user_id == user.id for g in guardians):
        role = "guardian"
    else:
        raise ApiError("仅学生本人或已授权监护人可确认文书", code=4001, http_status=403)
    if not doc.is_current:
        raise ApiError("仅可确认当前文书版本", code=4001, http_status=409)
    if action not in ("confirm", "reject"):
        raise ApiError("action 仅支持 confirm / reject", code=4001, http_status=400)
    if role == "student" and doc.status != "pending_student":
        raise ApiError("该文书当前无需学生确认", code=4001, http_status=400)
    if role == "guardian" and doc.status != "pending_guardian":
        raise ApiError("该文书当前无需监护人确认", code=4001, http_status=400)
    comment = (comment or "").strip() or None
    audit_write_or_raise(
        user.id,
        "student_document",
        "StudentDocumentConfirmation",
        {"document_id": doc.id, "role": role, "action": action},
    )
    conf = StudentDocumentConfirmation(
        document_id=doc.id,
        student_id=student.id,
        confirmer_user_id=user.id,
        confirmer_role=role,
        status="confirmed" if action == "confirm" else "rejected",
        comment=comment,
    )
    db.add(conf)
    if action == "reject":
        reason = comment or "未填写退回原因"
        doc.status = "rejected"
        doc.rejected_by_role = role
        doc.reject_reason = reason
        if role == "student":
            doc.student_confirmed = 0
            doc.student_comment = reason
        else:
            doc.guardian_confirmed = 0
            doc.guardian_comment = reason
        who = "学生" if role == "student" else "监护人"
        _notify_doc_staff(
            db,
            doc,
            student,
            f"文书被退回：{doc.title}（v{doc.version_no}）",
            f"{who}退回了「{doc.title}」第 {doc.version_no} 版，原因：{reason}。请修改后上传新版本。",
        )
    else:
        if role == "student":
            doc.student_confirmed = 1
            doc.student_confirmed_at = now()
            doc.student_comment = comment
            if guardians:
                doc.status = "pending_guardian"
                for g in guardians:
                    notify_send(
                        db,
                        user_id=g.guardian_user_id,
                        notification_type="document_pending_guardian",
                        title=f"家长确认文书：{doc.title}（v{doc.version_no}）",
                        content=f"学生已确认「{doc.title}」第 {doc.version_no} 版，请监护人查看并确认或退回修改。",
                        target_url="/qimei/?view=guardian",
                        channels=["system"],
                        related_type="student_document",
                        related_id=doc.id,
                    )
            else:
                doc.status = "confirmed"
                _notify_doc_staff(
                    db,
                    doc,
                    student,
                    f"文书已确认：{doc.title}（v{doc.version_no}）",
                    f"学生已确认「{doc.title}」第 {doc.version_no} 版。",
                )
        else:
            doc.guardian_confirmed = 1
            doc.guardian_confirmed_at = now()
            doc.guardian_comment = comment
            doc.status = "confirmed"
            notify_send(
                db,
                user_id=student.user_id,
                notification_type="document_confirmed",
                title=f"文书已确认：{doc.title}（v{doc.version_no}）",
                content=f"监护人已确认「{doc.title}」第 {doc.version_no} 版，文书正式生效。",
                target_url="/qimei/?view=progress",
                channels=["system"],
                related_type="student_document",
                related_id=doc.id,
            )
            _notify_doc_staff(
                db,
                doc,
                student,
                f"文书已确认：{doc.title}（v{doc.version_no}）",
                f"监护人已确认「{doc.title}」第 {doc.version_no} 版，文书正式生效。",
            )
    doc.update_time = now()
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc_to_dict(db, doc)


# ---------------- 顾问数字交接包 ----------------
def _is_staff_user(db: Session, user_id: int) -> bool:
    u = db.get(SysUser, user_id)
    if u is None:
        return False
    role = db.get(SysRole, u.role_id) if u.role_id else None
    role_code = role.role_code if role else ""
    return u.user_type in ("employee", "admin") and role_code not in (
        "parent",
        "guardian",
        "guardian_parent",
    )


def build_handover_snapshot(db: Session, student: StudentInfo) -> dict[str, Any]:
    s_user = db.get(SysUser, student.user_id)
    progress = []
    for p in list_student_progress(db, student):
        progress.append(
            {
                "id": p.id,
                "target_school": p.target_school,
                "target_major": p.target_major,
                "stage": p.stage,
                "stage_label": STAGE_LABELS.get(p.stage, p.stage),
                "progress_detail": p.progress_detail,
                "deadline": p.deadline.isoformat() if p.deadline else None,
                "next_action": p.next_action,
                "handler_id": p.handler_id,
                "last_updated": (p.update_time or p.create_time).isoformat(sep=" ")
                if (p.update_time or p.create_time)
                else None,
                "sla": compute_sla(p),
                "recent_events": [
                    {
                        "event_type": e.event_type,
                        "title": e.title,
                        "detail": e.detail,
                        "stage": e.stage,
                        "create_time": e.create_time.isoformat(sep=" ") if e.create_time else None,
                        "operator_name": e.operator_name,
                    }
                    for e in list_progress_events(db, p.id, limit=5)
                ],
            }
        )
    docs = db.scalars(
        select(StudentDocument)
        .where(StudentDocument.student_id == student.id, StudentDocument.is_current == 1)
        .order_by(StudentDocument.id.desc())
    ).all()
    profile = db.scalar(select(StudentPsychProfile).where(StudentPsychProfile.student_id == student.id))
    pending_alerts = db.scalar(
        select(func.count())
        .select_from(StudentHighRiskAlert)
        .where(StudentHighRiskAlert.student_id == student.id, StudentHighRiskAlert.status == "pending")
    ) or 0
    deadlines = db.scalars(
        select(AcademicDeadline)
        .where(AcademicDeadline.student_id == student.id, AcademicDeadline.status == "pending")
        .order_by(AcademicDeadline.deadline.asc())
        .limit(5)
    ).all()
    return {
        "generated_at": now().isoformat(sep=" "),
        "student": {
            "id": student.id,
            "name": s_user.real_name if s_user else "",
            "student_no": student.student_no,
            "school": student.school,
            "major": student.major,
            "grade": student.grade,
            "abroad_country": student.abroad_country,
            "class_teacher_id": student.class_teacher_id,
        },
        "progress": progress,
        "documents": [
            {
                "id": d.id,
                "title": d.title,
                "doc_type": d.doc_type,
                "version_no": d.version_no,
                "status": d.status,
                "status_label": DOC_STATUS_LABELS.get(d.status, d.status),
                "student_confirmed": bool(d.student_confirmed),
                "guardian_confirmed": bool(d.guardian_confirmed),
            }
            for d in docs
        ],
        "psych": {
            "latest_emotion_tag": profile.latest_emotion_tag if profile else None,
            "emotion_score": profile.emotion_score if profile else None,
            "emotion_degree": profile.emotion_degree if profile else None,
            "risk_level": profile.risk_level if profile else "low",
            "pending_high_risk_alerts": int(pending_alerts),
        },
        "upcoming_deadlines": [
            {
                "id": d.id,
                "title": d.title,
                "country": d.country,
                "exam_name": d.exam_name,
                "deadline": d.deadline.isoformat(sep=" ") if d.deadline else None,
                "deadline_type": d.deadline_type,
            }
            for d in deadlines
        ],
    }


def handover_to_dict(db: Session, row: StudentConsultantHandover) -> dict[str, Any]:
    from_user = db.get(SysUser, row.from_user_id)
    to_user = db.get(SysUser, row.to_user_id)
    student = db.get(StudentInfo, row.student_id)
    s_user = db.get(SysUser, student.user_id) if student else None
    return {
        "id": row.id,
        "student_id": row.student_id,
        "student_name": s_user.real_name if s_user else "",
        "from_user_id": row.from_user_id,
        "from_user_name": from_user.real_name if from_user else "",
        "to_user_id": row.to_user_id,
        "to_user_name": to_user.real_name if to_user else "",
        "reason": row.reason,
        "plan_summary": row.plan_summary,
        "decisions": row.decisions,
        "todos": row.todos or [],
        "risk_notes": row.risk_notes,
        "snapshot": row.snapshot or {},
        "status": row.status,
        "status_label": HANDOVER_STATUS_LABELS.get(row.status, row.status),
        "created_by": row.created_by,
        "accepted_by": row.accepted_by,
        "accepted_at": row.accepted_at.isoformat(sep=" ") if row.accepted_at else None,
        "create_time": row.create_time.isoformat(sep=" ") if row.create_time else None,
        "update_time": row.update_time.isoformat(sep=" ") if row.update_time else None,
    }


def create_consultant_handover(
    db: Session, user: AuthUser, data: dict[str, Any]
) -> dict[str, Any]:
    if not user.is_staff:
        raise ApiError("仅工作人员可创建顾问交接", code=4001, http_status=403)
    student_id = data.get("student_id")
    to_user_id = data.get("to_user_id")
    if not student_id or not to_user_id:
        raise ApiError("student_id 与 to_user_id 不能为空", code=4001, http_status=400)
    student = _student_for_access(db, user, int(student_id))
    to_user = db.get(SysUser, int(to_user_id))
    if to_user is None:
        raise ApiError("接收顾问不存在", code=4001, http_status=404)
    if to_user.id == user.id or to_user.status not in ("normal", "active") or not _is_staff_user(db, to_user.id):
        raise ApiError("接收人必须是顾问/工作人员账号", code=4001, http_status=400)
    todos = data.get("todos") or []
    if isinstance(todos, str):
        todos = [
            {"title": t.strip(), "status": "pending"}
            for t in todos.split("\n")
            if t.strip()
        ]
    if not isinstance(todos, list):
        todos = []
    row = StudentConsultantHandover(
        student_id=student.id,
        from_user_id=user.id,
        to_user_id=to_user.id,
        reason=data.get("reason"),
        plan_summary=data.get("plan_summary"),
        decisions=data.get("decisions"),
        todos=todos,
        risk_notes=data.get("risk_notes"),
        snapshot=build_handover_snapshot(db, student),
        status="pending",
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    audit_write_or_raise(
        user.id,
        "student_consultant_handover",
        "StudentConsultantHandover",
        {"handover_id": row.id, "student_id": student.id, "to_user_id": to_user.id},
    )
    notify_send(
        db,
        user_id=to_user.id,
        notification_type="consultant_handover",
        title="顾问交接待接收",
        content="请登录进度追踪核对交接包并确认是否接收。",
        target_url="/qimei/?view=progress",
        channels=["system"],
        related_type="student_consultant_handover",
        related_id=row.id,
    )
    db.commit()
    db.refresh(row)
    return handover_to_dict(db, row)


def list_consultant_handovers(
    db: Session,
    user: AuthUser,
    *,
    status: str | None = None,
    student_id: int | None = None,
) -> dict[str, Any]:
    if not user.is_staff:
        raise ApiError("仅工作人员可查看顾问交接", code=4001, http_status=403)
    stmt = select(StudentConsultantHandover).order_by(StudentConsultantHandover.id.desc())
    if not (user.is_manager or user.is_teacher):
        stmt = stmt.where(
            or_(
                StudentConsultantHandover.from_user_id == user.id,
                StudentConsultantHandover.to_user_id == user.id,
            )
        )
    if status:
        stmt = stmt.where(StudentConsultantHandover.status == status)
    if student_id is not None:
        _student_for_access(db, user, int(student_id))
        stmt = stmt.where(StudentConsultantHandover.student_id == int(student_id))
    rows = db.scalars(stmt).all()
    items = [handover_to_dict(db, r) for r in rows]
    return {"items": items, "total": len(items)}


def accept_consultant_handover(
    db: Session, user: AuthUser, handover_id: int
) -> dict[str, Any]:
    row = db.get(StudentConsultantHandover, handover_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise ApiError("交接记录不存在", code=4001, http_status=404)
    if not (user.id == row.to_user_id or user.is_manager or user.is_admin):
        raise ApiError("仅接收顾问或管理员可接收交接", code=4001, http_status=403)
    if row.status != "pending":
        raise ApiError("该交接当前不可接收", code=4001, http_status=400)
    student = db.get(StudentInfo, row.student_id)
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    recipient = db.get(SysUser, row.to_user_id, populate_existing=True)
    if (not recipient or recipient.status not in ("normal", "active")
            or row.from_user_id == row.to_user_id or not _is_staff_user(db, recipient.id)):
        raise ApiError("接收账号不可用，请重新指定顾问", http_status=409)
    from models import StudentTeamMember
    members = list(db.scalars(select(StudentTeamMember).where(
        StudentTeamMember.student_id == student.id,
        StudentTeamMember.user_id.in_((row.from_user_id, row.to_user_id)),
        StudentTeamMember.team_role.in_(("main_consultant", "consultant", "application_consultant")),
    ).order_by(StudentTeamMember.id).with_for_update().execution_options(populate_existing=True)))
    outgoing = [m for m in members if m.user_id == row.from_user_id and m.status == "active"]
    if outgoing:
        role = db.get(SysRole, recipient.role_id) if recipient.role_id else None
        if not role or role.role_code in ("teacher", "parent", "guardian", "guardian_parent", "student"):
            raise ApiError("该接收人无法承担顾问跟进", http_status=409)
    audit_write_or_raise(
        user.id, "student_consultant_handover", "StudentConsultantHandover",
        {"handover_id": row.id, "action": "accept", "student_id": student.id,
         "to_user_id": row.to_user_id, "roles": [m.team_role for m in outgoing]},
    )
    # 留存原成员与交接记录，只移交转出人当前承担的顾问职责。
    for old in outgoing:
        incoming = next((m for m in members if m.user_id == row.to_user_id
                         and m.team_role == old.team_role), None)
        if incoming is None:
            incoming = StudentTeamMember(student_id=student.id, user_id=row.to_user_id,
                                         team_role=old.team_role)
            db.add(incoming)
        incoming.is_primary = int(bool(old.is_primary or incoming.is_primary))
        incoming.status, incoming.removed_at = "active", None
        incoming.assigned_by, incoming.assigned_at = user.id, now()
        old.status, old.is_primary, old.removed_at = "inactive", 0, now()
    row.status = "accepted"
    row.accepted_by = user.id
    row.accepted_at = now()
    row.update_time = now()
    db.add(row)
    # 保留其他顾问负责的申请与已完成任务。
    from models import StudentApplicationTask
    for task in db.scalars(select(StudentApplicationTask).where(
            StudentApplicationTask.student_id == student.id, StudentApplicationTask.owner_id == row.from_user_id,
            StudentApplicationTask.status.in_(("todo", "pending", "in_progress"))).with_for_update()):
        task.owner_id = row.to_user_id
        task.reminder_sent_date = None
    progress_rows = list_student_progress(db, student)
    for p in progress_rows:
        if p.handler_id not in (row.from_user_id, None):
            continue
        p.handler_id = row.to_user_id
        p.update_time = now()
        db.add(p)
        _add_progress_event(
            db,
            p,
            user,
            "handover",
            "顾问交接：负责顾问变更",
            detail=f"由 {row.from_user_id} 交接至 {row.to_user_id}，交接记录 #{row.id}",
            stage=p.stage,
        )
    notify_send(
        db,
        user_id=row.from_user_id,
        notification_type="consultant_handover",
        title="顾问交接已接收",
        content="接收方已确认，请登录查看交接记录。",
        target_url="/qimei/?view=progress",
        channels=["system"],
        related_type="student_consultant_handover",
        related_id=row.id,
    )
    notify_send(
        db,
        user_id=student.user_id,
        notification_type="consultant_changed",
        title="你的负责顾问已变更",
        content="你的服务顾问已完成交接，新的负责顾问将为你继续跟进申请进度，历史进度与文书记录已完整保留。",
        target_url="/qimei/?view=progress",
        channels=["system"],
        related_type="application_progress",
        related_id=progress_rows[0].id if progress_rows else student.id,
    )
    db.commit()
    db.refresh(row)
    return handover_to_dict(db, row)


def cancel_consultant_handover(
    db: Session, user: AuthUser, handover_id: int
) -> dict[str, Any]:
    row = db.get(StudentConsultantHandover, handover_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise ApiError("交接记录不存在", code=4001, http_status=404)
    if not (user.id in (row.from_user_id, row.to_user_id) or user.is_manager or user.is_admin):
        raise ApiError("无权取消该交接", code=4001, http_status=403)
    if row.status != "pending":
        raise ApiError("仅待接收的交接可取消", code=4001, http_status=400)
    row.status = "cancelled"
    row.update_time = now()
    db.add(row)
    audit_write_or_raise(
        user.id,
        "student_consultant_handover",
        "StudentConsultantHandover",
        {"handover_id": row.id, "action": "cancel"},
    )
    db.commit()
    db.refresh(row)
    return handover_to_dict(db, row)
