"""C2 业务通知。中心持有渠道重试权，本地仅补偿有未受理依据的事件。"""
from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from clients import audit_write_or_raise, notify_send
from config import settings
from deps import AuthUser
from exceptions import ApiError
from models import (
    AcademicDeadline, StudentApplicationTask, StudentChargeItem, StudentDeadlineReminderLog,
    StudentInfo, StudentNotifyEvent as Event, StudentNotifyOutbox, StudentOperationLog,
)
from utils import now, to_iso

RETRY_MINUTES = (5, 30)
STATES = ("pending", "sending", "not_accepted", "accepted", "failed", "unknown", "sent", "obsolete")


def counters() -> dict:
    return dict.fromkeys((*STATES, "skipped"), 0)


def deadline_log(db, source_id, student_id, days_before, day):
    return db.scalar(select(StudentDeadlineReminderLog).filter_by(
        deadline_id=source_id, student_id=student_id, remind_days_before=days_before, sent_date=day,
    ).execution_options(populate_existing=True))


def _version(row):
    if isinstance(row, AcademicDeadline):
        return row.deadline.isoformat(timespec="seconds")
    if isinstance(row, StudentChargeItem):
        terms = [row.item_name, format(row.amount, ".2f"), row.trigger_condition]
        if row.terms_version > 1 or row.currency != "CNY":
            terms.extend([row.terms_version, row.currency, row.contract_id])
        return sha256(json.dumps(terms, ensure_ascii=False).encode()).hexdigest()
    return ""


def _key(kind, source_id, student_id, user_id, day, row):
    period = "" if kind == "extra_charge" else day.isoformat()
    return f"{kind}:{source_id}:{student_id}:{user_id}:{period}:{_version(row)}"


def _source(db, kind, source_id):
    model = {"deadline_reminder": AcademicDeadline, "task_reminder": StudentApplicationTask,
             "extra_charge": StudentChargeItem}[kind]
    return db.get(model, source_id, populate_existing=True)


def submit(db: Session, kind: str, source_id: int, student_id: int, user_id: int, current: datetime,
           *, days_before=None, legacy=False) -> str:
    """调用方先完成授权/审计。此处提交一个完整业务单元，包括新增费用与待提交事件。"""
    source = _source(db, kind, source_id)
    if source is None:
        return "skipped"
    key = _key(kind, source_id, student_id, user_id, current.date(), source)
    event = db.scalar(select(Event).where(Event.event_key == key).execution_options(populate_existing=True))
    if event is None:
        event = Event(event_key=key, kind=kind, source_id=source_id, student_id=student_id,
                      user_id=user_id, event_day=current.date(), days_before=days_before,
                      is_mock=int(settings.mock_base_services), status="unknown" if legacy else "pending",
                      next_at=None if legacy else current, create_time=current)
        db.add(event)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # 只有同一事件被另一扫描器先保存才允许跳过。
            if kind == "extra_charge" or db.scalar(select(Event.id).where(Event.event_key == key)) is None:
                raise
            return "skipped"
        if legacy:
            return "unknown"
    return _dispatch(db, event, current)


def _message(db, event, current):
    """提交前重新核对归属、时效和可见性，避免用历史消息补发。"""
    row = _source(db, event.kind, event.source_id)
    student = db.get(StudentInfo, event.student_id, populate_existing=True)
    if not row or not student:
        return None
    if event.event_key != _key(event.kind, row.id, student.id, event.user_id, event.event_day, row):
        return None
    if event.kind != "task_reminder" and student.user_id != event.user_id:
        return None
    if event.kind != "extra_charge" and event.event_day != current.date():
        return None
    if event.kind == "deadline_reminder":
        from services.academic_service import DEADLINE_TYPE_LABELS, _effective_setting
        if (row.status not in ("pending", "reminded") or not row.reminder_enabled
                or row.student_id not in (None, student.id) or student.status != "active" or row.deadline < current):
            return None
        enabled, days = _effective_setting(db, student.id, row)
        if not enabled or event.days_before not in days:
            return None
        when = f"还有 {event.days_before} 天截止" if event.days_before else "今天截止"
        label = DEADLINE_TYPE_LABELS.get(row.deadline_type, "")
        return dict(title=f"【DDL提醒】{row.title} {when}",
                    content=f"你有一个{label}节点“{row.title}”，截止时间 {row.deadline:%Y-%m-%d %H:%M}（{when}）。"
                            "请及时检查论文/考试安排/材料是否就绪。",
                    target_url="/qimei/?view=academic", related_type="academic_deadline")
    if event.kind == "task_reminder":
        from services.workspace_service import _can_notify_owner
        if (row.student_id != student.id or row.owner_id != event.user_id or not _can_notify_owner(db, row)
                or row.status not in ("todo", "in_progress") or not row.due_at
                or row.due_at > current + timedelta(days=1) or row.reminder_sent_date == event.event_day):
            return None
        return dict(title="任务已逾期" if row.due_at < current else "任务即将到期",
                    content=f"{row.title}（截止 {to_iso(row.due_at)}）",
                    target_url="/qimei/?view=workspace", related_type="task")
    if row.student_id != student.id or row.charge_type != "extra" or row.status != "pending":
        return None
    return dict(title="有一项额外费用需要确认",
                content=f"{row.item_name}：{row.amount:.2f} {row.currency}。{row.trigger_condition or ''} 请确认是否同意后再支付。",
                target_url="/qimei/?view=workspace", related_type="student_charge_item")


def _apply(db, event, current):
    """业务状态与回执同事务落库。迟到回执不得重开已取消、已改派或已改价的事项。"""
    row = _source(db, event.kind, event.source_id)
    if not row or _key(event.kind, row.id, event.student_id, event.user_id, event.event_day, row) != event.event_key:
        return
    sent = event.status == "sent"
    if event.kind == "deadline_reminder":
        log = deadline_log(db, row.id, event.student_id, event.days_before, event.event_day)
        if log is None:
            log = StudentDeadlineReminderLog(deadline_id=row.id, student_id=event.student_id,
                                             remind_days_before=event.days_before, sent_date=event.event_day)
            db.add(log)
        if log.status != "sent":
            log.status = event.status
        if sent and row.status == "pending" and row.deadline >= current:
            row.status = "reminded"
    elif sent and event.kind == "task_reminder":
        if (row.status in ("todo", "in_progress") and row.due_at
                and row.owner_id == event.user_id and row.student_id == event.student_id
                and (not row.reminder_sent_date or row.reminder_sent_date < event.event_day)):
            row.reminder_sent_date = event.event_day
    elif sent and event.kind == "extra_charge" and _message(db, event, current):
        row.notified_before_charge = 1
        row.notified_at = current
        row.status = "notified"


def _record(event, current, *, operator=None):
    # 原始通知始终留在出站表，查询接口只返回可核对的编号与结果。
    event.receipts = [*event.receipts, {
        "attempt": event.attempts, "at": to_iso(current), "send_status": event.status,
        "log_id": event.log_id, "outbox_id": event.outbox_id, "operator_id": operator,
    }]


def _log_conflict(db, event, log_id):
    if not log_id:
        return False
    if db.scalar(select(Event.id).where(Event.log_id == log_id, Event.id != event.id)):
        return True
    # 同时检查非 C2 出站记录，防止用其他服务通知的编号登记成功。
    other = select(StudentNotifyOutbox.id).where(
        StudentNotifyOutbox.is_mock == 0, StudentNotifyOutbox.status.in_(("sent", "accepted", "failed")),
        StudentNotifyOutbox.response.like(f'{{"log_id": {log_id},%'),
    )
    if event.outbox_id is not None:
        other = other.where(StudentNotifyOutbox.id != event.outbox_id)
    return db.scalar(other.limit(1)) is not None


def charge_notified(db, row, user_id):
    key = _key("extra_charge", row.id, row.student_id, user_id, None, row)
    event = db.scalar(select(Event).where(Event.event_key == key).execution_options(populate_existing=True))
    if event:
        return event.status == "sent" and event.is_mock == int(settings.mock_base_services)
    if row.terms_version > 1:
        return False
    # 旧费用只认可同一用户、同一费用、同一环境中留有明确成功证据的出站记录。
    previous = db.scalar(select(StudentNotifyOutbox).filter_by(
        user_id=user_id, notification_type="extra_charge", related_id=row.id,
        is_mock=int(settings.mock_base_services),
    ).order_by(StudentNotifyOutbox.id.desc()).limit(1))
    if not previous or previous.status != "sent":
        return False
    if previous.is_mock:
        return True
    try:
        receipt = json.loads(previous.response or "")
    except ValueError:
        return False
    return (isinstance(receipt, dict) and receipt.get("send_status") == "sent"
            and type(receipt.get("log_id")) is int and receipt["log_id"] > 0)


def _dispatch(db, event, current):
    if (event.status not in ("pending", "not_accepted") or event.is_mock != int(settings.mock_base_services)
            or not event.next_at or event.next_at > current):
        return "skipped"
    try:
        # revision 比较保证并发提交只有一方能成功认领。进程中断不能把未确认的请求当成未发送。
        event.status = "sending"
        event.attempts += 1
        event.next_at = current + timedelta(seconds=max(120, 3 * settings.http_timeout))
        db.commit()
    except StaleDataError:
        db.rollback()
        return "skipped"
    message = _message(db, event, current)
    event.next_at = None
    if not message:
        event.status = "obsolete"
    else:
        receipt = notify_send(db, user_id=event.user_id, notification_type=event.kind,
                              related_id=event.source_id, track_acceptance=True, **message)
        event.outbox_id = receipt["outbox_id"]
        log_id = receipt["log_id"]
        if _log_conflict(db, event, log_id):
            event.status = "unknown"
            db.get(StudentNotifyOutbox, event.outbox_id).status = "unknown"
        else:
            event.status = receipt["send_status"]
            event.log_id = log_id
        if event.status == "not_accepted" and event.attempts <= len(RETRY_MINUTES):
            event.next_at = current + timedelta(minutes=RETRY_MINUTES[event.attempts - 1])
        _record(event, current)
        _apply(db, event, current)
    db.commit()
    return event.status


def recover(db: Session, *, current: datetime | None = None) -> dict:
    current = current or now()
    stats = counters()
    due = db.scalars(select(Event).where(
        Event.is_mock == int(settings.mock_base_services), Event.next_at <= current,
        Event.status.in_(("pending", "not_accepted", "sending")),
    ).order_by(Event.next_at, Event.id).limit(500)).all()
    for event in due:
        if event.status != "sending":
            stats[_dispatch(db, event, current)] += 1
            continue
        try:
            event.status, event.next_at = "unknown", None
            _record(event, current)
            _apply(db, event, current)
            db.commit()
            stats["unknown"] += 1
        except StaleDataError:
            db.rollback()
            stats["skipped"] += 1
    return stats


def _view(event):
    return {name: getattr(event, name) for name in (
        "id", "kind", "source_id", "student_id", "user_id", "event_day", "attempts", "status",
        "log_id", "outbox_id", "is_mock", "next_at", "update_time", "receipts",
    )}


def _manager(user):
    if not user.is_staff or not user.is_manager:
        raise ApiError("仅管理人员可核对通知", http_status=403)


def list_events(db, user, *, status=None, before_id=None, event_id=None):
    _manager(user)
    stmt = select(Event)
    if status:
        if status not in STATES:
            raise ApiError("不支持的通知状态", http_status=400)
        stmt = stmt.where(Event.status == status)
    if event_id is not None:
        stmt = stmt.where(Event.id == event_id)
    if before_id is not None:
        stmt = stmt.where(Event.id < before_id)
    return {"items": [_view(row) for row in db.scalars(stmt.order_by(Event.id.desc()).limit(100))]}


def reconcile(db, user, event_id, *, attempt, outcome, reference, log_id=None):
    """人工核对通知中心后的登记。明确未受理才释放给调度器，核对操作本身不发通知。"""
    _manager(user)
    if (type(attempt) is not int or attempt < 0 or not isinstance(reference, str)
            or not 1 <= len(reference.strip()) <= 100 or outcome not in ("accepted", "sent", "failed", "not_accepted")
            or (log_id is not None and (type(log_id) is not int or not 0 < log_id < 2**63))
            or (outcome in ("accepted", "sent") and log_id is None)
            or (outcome == "not_accepted" and log_id is not None)):
        raise ApiError("请填写核对凭据、提交轮次及匹配的中心回执编号", http_status=400)
    event = db.get(Event, event_id, populate_existing=True)
    if not event:
        raise ApiError("通知事件不存在", http_status=404)
    if event.attempts != attempt or event.is_mock != int(settings.mock_base_services):
        raise ApiError("事件轮次或运行环境已变化", http_status=409)
    # 自动补偿次数耗尽后，管理员再次核实未受理可放行一次，不重置提交轮次。
    resume = event.status == outcome == "not_accepted" and event.next_at is None
    if not resume and event.status == outcome and event.log_id == log_id:
        return _view(event)
    if ((not resume and event.status not in ("unknown", "failed", "accepted"))
            or (event.log_id is not None and log_id != event.log_id)
            or (event.status == "accepted" and outcome not in ("sent", "failed"))
            or _log_conflict(db, event, log_id)):
        raise ApiError("与已记录的状态或回执冲突", http_status=409)
    audit_write_or_raise(user.id, Event.__tablename__, "StudentNotifyEvent",
                         {"event_id": event.id, "attempt": attempt, "from": event.status,
                          "to": outcome, "log_id": log_id})
    current = now()
    db.add(StudentOperationLog(student_id=event.student_id, target_table=Event.__tablename__,
                               target_id=event.id, operator_id=user.id, action="notify_reconcile",
                               detail=json.dumps({"reference": reference.strip(), "attempt": attempt,
                                                  "from": event.status, "to": outcome, "log_id": log_id})))
    event.status, event.log_id = outcome, log_id
    event.next_at = current if outcome == "not_accepted" else None
    _record(event, current, operator=user.id)
    try:
        _apply(db, event, current)
        db.commit()
    except (StaleDataError, IntegrityError) as exc:
        db.rollback()
        raise ApiError("回执已变化，请重新核对", http_status=409) from exc
    return _view(event)
