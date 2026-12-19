"""学生沉默召回。只用业务操作日志和通知回执，不改变心理风险评级。"""
import json
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from config import settings
from clients import AuditError, audit_write_or_raise, notify_send
from deps import AuthUser
from exceptions import ApiError
from models import (
    StudentInfo, StudentNotifyOutbox, StudentOperationLog, StudentPsychProfile,
    StudentTeamMember, SysRole, SysUser,
)
from services import psych_service
from utils import now

DAY = timedelta(days=1)
OUTBOX = "student_notify_outbox"
STAGES = {
    "first": "silence_recall", "second": "silence_followup",
    "consultant": "silence_high_risk", "manager": "silence_escalation",
}
ACTIONS = tuple("recall_" + stage for stage in (*STAGES, "unreachable", "closed"))


def _latest(student_id=None):
    query = select(StudentOperationLog).where(
        StudentOperationLog.target_table == OUTBOX, StudentOperationLog.action.in_(ACTIONS),
    )
    if student_id is not None:
        return query.where(StudentOperationLog.student_id == student_id).order_by(StudentOperationLog.id.desc()).limit(1)
    return query


def _owner(db, student, stage):
    if stage in ("first", "second"):
        return db.scalar(select(SysUser.id).where(
            SysUser.id == student.user_id, SysUser.user_type == "student",
            SysUser.status.in_(("normal", "active"))))
    # 优先主顾问，再查在职顾问及申请进度负责人。不使用班主任兜底。
    staff = select(SysUser).outerjoin(SysRole, SysRole.id == SysUser.role_id).where(
        SysUser.status.in_(("normal", "active")), SysUser.user_type.in_(("employee", "admin")),
        SysRole.role_code.not_in(("teacher", "parent", "guardian", "guardian_parent", "student")),
    )
    consultant = db.scalar(staff.join(StudentTeamMember, StudentTeamMember.user_id == SysUser.id).where(
        StudentTeamMember.student_id == student.id, StudentTeamMember.status == "active",
        StudentTeamMember.team_role.in_(("main_consultant", "consultant", "application_consultant")),
    ).order_by((StudentTeamMember.team_role == "main_consultant").desc(),
               StudentTeamMember.is_primary.desc(), StudentTeamMember.id.desc()).limit(1))
    if consultant is None:
        handler = psych_service.find_consultant(db, student)
        if handler:
            consultant = db.scalar(staff.where(SysUser.id == handler.id))
    if stage == "consultant":
        return consultant.id if consultant else None
    managers = staff.where(SysRole.role_code.in_(("manager", "director", "ceo", "admin")))
    if consultant:
        managers = managers.where(SysUser.id != consultant.id)
        if consultant.department:
            managers = managers.order_by((SysUser.department == consultant.department).desc())
    manager = db.scalar(managers.order_by((SysRole.role_code == "manager").desc(), SysUser.id).limit(1))
    return manager.id if manager else None


def _record(db, student, stage, current, outbox_id=None, operator=None):
    row = StudentOperationLog(student_id=student.id, action="recall_" + stage, target_table=OUTBOX,
                              target_id=outbox_id, operator_id=operator, create_time=current)
    db.add(row)
    db.flush()
    return row


def _send(db, student, profile, stage, current, days, operator=None):
    owner = _owner(db, student, stage)
    if stage == "consultant" and not owner:
        stage = "manager"
        owner = _owner(db, student, stage)
    if not owner:
        return {"stage": stage, "status": "unassigned"}
    audit_write_or_raise(operator or "system", OUTBOX, "StudentNotifyOutbox",
                         {"student_id": student.id, "action": "recall_" + stage, "recipient": owner})
    if stage == "first":
        title = "好久不见，最近还好吗？"
        content = psych_service.build_care_push(
            db, student.abroad_country,
            greeting_text=f"已经 {days} 天没聊了，最近过得怎么样？有需要可以随时找我。",
        )
    elif stage == "second":
        title = "还有什么需要帮助的吗？"
        content = "昨天给你留了消息。方便时回复一下近况，或告诉我们需要哪些帮助。"
    else:
        title = "高风险跟进提醒" if stage == "consultant" else "高风险跟进升级"
        content = "学生连续未回复，请主动联系并反馈结果。" if stage == "consultant" else "学生持续未回复，请负责人核实联系情况并跟进。"
    receipt = notify_send(
        db, user_id=owner, notification_type=STAGES[stage], title=title, content=content,
        related_type="student", related_id=student.id,
        target_url="/qimei/?view=chat" if stage in ("first", "second") else None,
    )
    event = _record(db, student, stage, current, receipt["outbox_id"], operator)
    if receipt["send_status"] == "sent" and stage in ("first", "second"):
        profile.last_silence_recall_time = current
    return {"stage": stage, "status": receipt["send_status"], "event_id": event.id}


def _lock(db, sid):
    student = db.scalar(select(StudentInfo).where(StudentInfo.id == sid, StudentInfo.status == "active")
                        .with_for_update().execution_options(populate_existing=True))
    if not student:
        return None, None
    profile = db.scalar(select(StudentPsychProfile).where(StudentPsychProfile.student_id == sid)
                        .with_for_update().execution_options(populate_existing=True))
    return student, profile


def _next(db, student, profile, current, days):
    last = (profile and profile.last_interaction_time) or student.create_time
    if current - last < DAY * days:
        return None
    event = db.scalar(_latest(student.id).with_for_update())
    if not event or event.create_time <= last:
        # 兼容旧版已发过的首条召回。
        first = profile and profile.last_silence_recall_time
        if not event and first and first > last:
            return "second" if current - first >= DAY else None
        return "first"
    stage = event.action.removeprefix("recall_")
    if stage == "closed":
        return None
    if stage == "unreachable":
        return "manager"
    receipt = db.get(StudentNotifyOutbox, event.target_id)
    if not receipt or receipt.status == "unknown":
        return None
    if receipt.status == "failed":
        return stage if current - event.create_time >= DAY else None
    if receipt.status != "sent":
        return None
    if stage in ("consultant", "manager"):
        # 改派后只通知当前有效接收人。
        return stage if _owner(db, student, stage) != receipt.user_id else None
    confirmed = profile and profile.last_silence_recall_time
    if current - max(event.create_time, confirmed or event.create_time) >= DAY:
        return {"first": "second", "second": "consultant"}[stage]
    return None


def scan(db: Session, days: int, current: datetime) -> dict:
    cutoff = current - DAY * days
    ids = db.scalars(select(StudentInfo.id).outerjoin(
        StudentPsychProfile, StudentPsychProfile.student_id == StudentInfo.id,
    ).where(StudentInfo.status == "active",
            func.coalesce(StudentPsychProfile.last_interaction_time, StudentInfo.create_time) <= cutoff)
        .order_by(StudentInfo.id)).all()
    stats = dict(days=days, scanned=len(ids), sent=0, skipped=0, failed=0, unknown=0,
                 unassigned=0, blocked=0, consultant=0, manager=0)
    for sid in ids:
        try:
            student, profile = _lock(db, sid)
            stage = _next(db, student, profile, current, days) if student else None
            from services.care_preferences import allowed
            if stage in ("first","second") and not allowed(db,sid,current,recall=True):
                stage = None
            if not stage:
                stats["skipped"] += 1
                db.commit()
                continue
            if profile is None:
                profile = psych_service.get_or_create_profile(db, sid)
            result = _send(db, student, profile, stage, current, days)
            db.commit()
            stats[result["status"]] += 1
            if result["status"] == "sent" and result["stage"] in ("consultant", "manager"):
                stats[result["stage"]] += 1
        except AuditError:
            db.rollback()
            stats["blocked"] += 1
    return stats


def _current_assignment(db, user, student, profile, event):
    if (not student or not profile or not event or not user.is_staff
            or event.action not in ("recall_consultant", "recall_manager")
            or (profile.last_interaction_time and profile.last_interaction_time >= event.create_time)):
        return False
    receipt = db.get(StudentNotifyOutbox, event.target_id)
    return bool(receipt and receipt.user_id == user.id
                and _owner(db, student, event.action.removeprefix("recall_")) == user.id)


def pending(db: Session, user: AuthUser) -> list[dict]:
    latest = _latest().with_only_columns(func.max(StudentOperationLog.id)).group_by(StudentOperationLog.student_id)
    rows = db.scalars(select(StudentOperationLog).join(
        StudentNotifyOutbox, StudentNotifyOutbox.id == StudentOperationLog.target_id,
    ).where(StudentOperationLog.id.in_(latest), StudentNotifyOutbox.user_id == user.id,
            StudentOperationLog.action.in_(("recall_consultant", "recall_manager")))
        .order_by(StudentOperationLog.id.desc())).all()
    items = []
    for event in rows:
        student = db.get(StudentInfo, event.student_id)
        profile = db.scalar(select(StudentPsychProfile).where(StudentPsychProfile.student_id == event.student_id))
        if student and student.status == "active" and _current_assignment(db, user, student, profile, event):
            items.append({"event_id": event.id, "student_id": student.id, "student_no": student.student_no,
                          "stage": event.action.removeprefix("recall_"), "priority": "high",
                          "notify_status": db.get(StudentNotifyOutbox, event.target_id).status})
    return items


def feedback(db: Session, user: AuthUser, event_id: int, outcome: str, *, current=None) -> dict:
    current = current or now()
    event = db.get(StudentOperationLog, event_id)
    if not event or event.target_table != OUTBOX:
        raise ApiError("无法处理此跟进", http_status=403)
    student, profile = _lock(db, event.student_id)
    latest = db.scalar(_latest(event.student_id).with_for_update())
    if not latest or latest.id != event_id or not _current_assignment(db, user, student, profile, event):
        raise ApiError("非当前跟进人或该跟进已结束", http_status=403)
    if outcome not in ("contacted", "unreachable") or (event.action == "recall_manager" and outcome != "contacted"):
        raise ApiError("跟进结果无效", http_status=400)
    audit_write_or_raise(user.id, "student_operation_log", "StudentOperationLog",
                         {"event_id": event_id, "outcome": outcome})
    stage = "closed" if outcome == "contacted" else "unreachable"
    _record(db, student, stage, current, operator=user.id)
    result = {"stage": stage, "status": "recorded"}
    if stage == "unreachable":
        # 先保存顾问的明确反馈，即使升级通知审计暂不可用也能由调度器恢复。
        try:
            result = _send(db, student, profile, "manager", current, 0, user.id)
        except AuditError:
            result = {"stage": "manager", "status": "blocked"}
    db.commit()
    return result


def unresolved(db: Session, user: AuthUser) -> list[dict]:
    """仅列出当前轮仍需人工核实的通知，不返回学生原话和联系方式。"""
    from services.notification_service import _manager
    _manager(user)
    event, receipt = StudentOperationLog, StudentNotifyOutbox
    latest = _latest().with_only_columns(func.max(event.id)).group_by(event.student_id)
    rows = db.execute(select(event, receipt).join(receipt, receipt.id == event.target_id)
        .join(StudentInfo, StudentInfo.id == event.student_id)
        .join(StudentPsychProfile, StudentPsychProfile.student_id == event.student_id)
        .where(event.id.in_(latest), StudentInfo.status == "active", receipt.status == "unknown",
               receipt.is_mock == int(settings.mock_base_services), receipt.related_type == "student",
               receipt.related_id == event.student_id,
               (StudentPsychProfile.last_interaction_time.is_(None)
                | (StudentPsychProfile.last_interaction_time < event.create_time)))
        .order_by(event.id).limit(100))
    return [{"event_id": e.id, "outbox_id": r.id, "stage": e.action.removeprefix("recall_"),
             "submitted_at": e.create_time.isoformat(), "status": r.status} for e, r in rows]


def reconcile(db: Session, user: AuthUser, event_id: int, body: dict, *, current=None):
    """只对当前轮未知通知作有凭据的人工核对，不经此接口发送。"""
    from models import StudentNotifyEvent
    from services.notification_service import _manager
    _manager(user)
    outcome, log_id, reference = body.get("outcome"), body.get("log_id"), body.get("reference")
    if (outcome not in ("sent", "not_accepted") or not isinstance(reference, str)
            or not 1 <= len(reference.strip()) <= 100
            or (outcome == "sent" and (type(log_id) is not int or not 0 < log_id < 2**63))
            or (outcome == "not_accepted" and log_id is not None)):
        raise ApiError("请提供核实凭据和匹配的回执编号", http_status=400)
    current = current or now()
    sid = db.scalar(select(StudentOperationLog.student_id).filter_by(id=event_id, target_table=OUTBOX))
    student, profile = _lock(db, sid)
    event = db.scalar(_latest(sid).with_for_update()) if student else None
    if (not profile or not event or event.id != event_id or not event.target_id
            or (profile.last_interaction_time and profile.last_interaction_time >= event.create_time)):
        raise ApiError("本轮跟进已结束或发生变化", http_status=409)
    stage = event.action.removeprefix("recall_")
    row = db.get(StudentNotifyOutbox, event.target_id, with_for_update=True, populate_existing=True)
    if (not row or row.status != "unknown" or row.is_mock != int(settings.mock_base_services)
            or row.related_type != "student" or row.related_id != sid
            or row.notification_type != STAGES.get(stage) or row.user_id != _owner(db, student, stage)):
        raise ApiError("当前回执或接收人已变化", http_status=409)
    try:
        original = json.loads(row.response or "{}")
    except ValueError:
        original = None
    if (not isinstance(original, dict) or original.get("log_id") not in (None, log_id)
            or log_id and (db.scalar(select(StudentNotifyEvent.id).filter_by(log_id=log_id))
                or db.scalar(select(StudentNotifyOutbox.id).where(
                    StudentNotifyOutbox.id != row.id, StudentNotifyOutbox.is_mock == row.is_mock,
                    StudentNotifyOutbox.response.like(f'{{"log_id": {log_id},%'))))):
        raise ApiError("回执编号与既有记录冲突", http_status=409)
    audit_write_or_raise(user.id, OUTBOX, "StudentNotifyOutbox",
                         {"event_id":event_id, "outcome":outcome, "log_id":log_id})
    row.status = "sent" if outcome == "sent" else "failed"
    row.response = json.dumps({"log_id":log_id, "send_status":row.status, "reconciled":True,
                               "previous":original})
    db.add(StudentOperationLog(student_id=sid, target_table=OUTBOX, target_id=row.id,
                               action="recall_reconcile", operator_id=user.id, create_time=current,
                               detail=json.dumps({"event_id":event.id, "reference":reference.strip(),
                                                  "outcome":outcome, "log_id":log_id})))
    if row.status == "sent" and stage in ("first", "second"):
        profile.last_silence_recall_time = current
    db.commit()
    return {"event_id":event_id, "status":row.status}
