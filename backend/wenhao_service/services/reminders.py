from collections import defaultdict
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select

from ..models import Delivery, History, Log, Setting, TaskInfo, Todo
from ..schemas.contracts import Notice, Policy, Rule
from .notifications import digest, enqueue, mask, quiet, read_setting

LABELS = {
    "leave_approval": "请假审批",
    "complaint_follow": "投诉跟进",
    "confirmation": "信息确认",
    "report_remind": "日报提交",
    "psych_alert": "预警跟进",
    "custom": "其他事项",
    "reception": "人工接待",
}
OPEN = ("pending", "in_progress")


def register(db, req, t):
    key = digest(req.todo_type, req.related_type, req.related_id)
    info = db.scalar(select(TaskInfo).where(TaskInfo.business_key == key))
    if info:
        return db.get(Todo, info.todo_id)
    task = Todo(
        **req.model_dump(exclude={"todo_type", "target_url", "title", "description"}),
        todo_type="custom"
        if req.todo_type in ("confirmation", "reception")
        else req.todo_type,
        title=mask(req.title),
        description=mask(req.description),
        create_time=t,
    )
    db.add(task)
    db.flush()
    db.add(
        TaskInfo(
            todo_id=task.id,
            business_key=key,
            kind=req.todo_type,
            target_url=req.target_url,
        )
    )
    db.add(
        History(
            todo_id=task.id, assignee_id=req.assignee_id, action="pending", event_time=t
        )
    )
    return task


def change(db, id, req, t):
    task = db.get(Todo, id)
    info = db.get(TaskInfo, id)
    if not info or not task:
        raise HTTPException(404, "待办不存在")
    who = req.assignee_id or task.assignee_id
    if task.status == req.status and who == task.assignee_id:
        return
    if task.status not in OPEN:
        raise HTTPException(409, "待办已结束")
    if who != task.assignee_id:
        info.daily_count = 0
        info.last_reminder = None
    task.assignee_id = who
    task.status = req.status
    if req.status not in OPEN:
        task.completed_time = t
    db.add(History(todo_id=id, assignee_id=who, action=req.status, event_time=t))


def eligible(task, info, rule, t):
    last = info.last_reminder
    if not rule.include_in_progress and task.status != "pending":
        return False
    if last and last.date() == t.date() and info.daily_count >= rule.daily_limit:
        return False
    if rule.mode == "daily":
        point = t.replace(
            hour=int(rule.at[:2]), minute=int(rule.at[3:]), second=0, microsecond=0
        )
        return task.create_time <= point <= t and (not last or last < point)
    if rule.mode == "deadline":
        if (
            not task.due_time
            or task.due_time - timedelta(minutes=rule.before_minutes) > t
        ):
            return False
    elif task.create_time + timedelta(minutes=rule.first_minutes) > t:
        return False
    return not last or last + timedelta(minutes=rule.interval_minutes) <= t


def scan(db, run, t):
    rules = {}
    policy = Policy(**read_setting(db, "policy", {}))
    for cfg in db.scalars(select(Setting).where(Setting.name.like("rule:%"))):
        r = Rule(**cfg.value)
        if (
            r.enabled
            and (not run.todo_type or run.todo_type == r.todo_type)
            and not (
                (r.weekdays_only and t.weekday() > 4) or quiet(r, t) or quiet(policy, t)
            )
        ):
            rules[r.todo_type] = r
    groups = defaultdict(list)
    if rules:
        pending = set()
        for ids in db.scalars(
            select(Delivery.todo_ids)
            .join(Log, Log.id == Delivery.log_id)
            .where(Log.status == "pending", Log.notification_type == "todo_reminder")
        ):
            pending.update(ids or [])
        for task, info in db.execute(
            select(Todo, TaskInfo)
            .join(TaskInfo, Todo.id == TaskInfo.todo_id)
            .where(Todo.status.in_(OPEN), TaskInfo.kind.in_(rules))
            .order_by(Todo.id)
        ):
            if task.id not in pending and eligible(task, info, rules[info.kind], t):
                groups[task.assignee_id, info.kind].append(info)
    logs = []
    if not run.dry_run:
        for (uid, kind), infos in groups.items():
            ids = [i.todo_id for i in infos]
            msg = Notice(
                user_id=uid,
                notification_type="todo_reminder",
                channels=rules[kind].channels,
                title=LABELS[kind] + "提醒",
                content=f"您有 {len(ids)} 条{LABELS[kind]}待处理，是否现在查看？",
                target_url="/api/wenhao/web/#todos",
                idempotency_key=digest(kind, ids, t.isoformat()),
            )
            batch = enqueue(db, msg, t, ids)
            logs.extend(batch)
            for info in infos:
                info.daily_count = (
                    info.daily_count + 1
                    if info.last_reminder and info.last_reminder.date() == t.date()
                    else 1
                )
                info.last_reminder = t
                db.add(
                    History(
                        todo_id=info.todo_id,
                        assignee_id=uid,
                        action="remind",
                        event_time=t,
                        log_ids=batch,
                    )
                )
    return {
        "dry_run": run.dry_run,
        "task_count": sum(map(len, groups.values())),
        "batch_count": len(groups),
        "log_ids": logs,
    }
