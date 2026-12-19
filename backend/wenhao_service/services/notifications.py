import hashlib
import json
import logging
import os
import re
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select

from ..models import Delivery, Log, Setting, TaskInfo, Todo
from ..schemas.contracts import Policy, Rule

logger = logging.getLogger(__name__)


def digest(*parts):
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def mask(text):
    text = re.sub(r"(?<!\d)(1\d{2})\d{4}(\d{4})(?!\d)", r"\1****\2", text or "")
    return re.sub(r"[\w.+-]+@[\w.-]+", "[邮箱已隐藏]", text)


def quiet(policy, t):
    a, b = policy.quiet_start, policy.quiet_end
    h = t.strftime("%H:%M")
    return a <= h < b if a <= b else h >= a or h < b


def read_setting(db, key, default):
    row = db.get(Setting, key)
    return row.value if row else default


def render(db, msg):
    if not msg.template_code:
        return mask(msg.title), mask(msg.content)
    tpl = read_setting(db, "template:" + msg.template_code, None)
    if not tpl:
        raise HTTPException(404, "通知模板不存在")

    def substitute(match):
        name = match.group(1)
        if name not in msg.variables:
            raise HTTPException(422, "缺少模板变量 " + name)
        return str(msg.variables[name])

    values = [
        mask(re.sub(r"\{([a-zA-Z][\w-]*)\}", substitute, tpl[k]))
        for k in ("title", "content")
    ]
    if (
        not values[0].strip()
        or not values[1].strip()
        or len(values[0]) > 255
        or len(values[1]) > 4000
    ):
        raise HTTPException(422, "模板结果为空或超长")
    return values


def enqueue(db, msg, t, todo_ids=None):
    """Caller serializes writes. Commit the outbox before any provider call."""
    title, content = render(db, msg)
    payload = msg.model_dump(exclude={"idempotency_key", "channels"})
    fingerprint = digest(payload, sorted(set(msg.channels)))
    key = msg.idempotency_key or digest(fingerprint, t.strftime("%Y%m%d%H%M"))
    ids = []
    for channel in dict.fromkeys(msg.channels):
        event = digest("reminder" if todo_ids else "direct", msg.user_id, key, channel)
        existing = db.scalar(select(Delivery).where(Delivery.event_key == event))
        if existing:
            if existing.fingerprint != fingerprint:
                raise HTTPException(409, "幂等键已用于其他内容")
            ids.append(existing.log_id)
            continue
        log = Log(
            user_id=msg.user_id,
            notification_type=msg.notification_type,
            related_type=msg.related_type,
            related_id=msg.related_id,
            channel=channel,
            title=title,
            content=content,
            target_url=msg.target_url,
            create_time=t,
        )
        db.add(log)
        db.flush()
        db.add(
            Delivery(
                log_id=log.id,
                event_key=event,
                fingerprint=fingerprint,
                todo_ids=todo_ids,
                urgent=int(msg.priority == "urgent"),
            )
        )
        ids.append(log.id)
    db.flush()
    return ids


def external(log, event):
    if os.getenv("MOCK_BASE_SERVICES", "false").lower() == "true":
        logger.warning("[MOCK] 模拟投递 channel=%s log_id=%s", log.channel, log.id)
        return True
    url = os.getenv("WENHAO_CHANNEL_URL")
    key = os.getenv("WENHAO_CHANNEL_KEY")
    if not (url and key):
        raise ValueError("渠道未配置")
    r = httpx.post(
        url,
        json={
            k: getattr(log, k)
            for k in (
                "channel",
                "user_id",
                "title",
                "content",
                "target_url",
                "notification_type",
            )
        },
        headers={"X-Service-Key": key, "Idempotency-Key": event},
        timeout=4,
        trust_env=False,
    )
    r.raise_for_status()
    result = r.json()
    if (
        not isinstance(result, dict)
        or result.get("code") != 0
        or not isinstance(result.get("data"), dict)
        or result["data"].get("send_status") != "sent"
    ):
        raise ValueError("渠道未接收")
    return False


def refresh_summary(db, log, d, t):
    rows = db.execute(
        select(Todo, TaskInfo)
        .join(TaskInfo, Todo.id == TaskInfo.todo_id)
        .where(
            Todo.id.in_(d.todo_ids),
            Todo.assignee_id == log.user_id,
            Todo.status.in_(["pending", "in_progress"]),
        )
    ).all()
    if not rows:
        return False
    cfg = read_setting(db, "rule:" + rows[0][1].kind, None)
    if not cfg or not cfg["enabled"] or log.channel not in cfg["channels"]:
        return False
    rule = Rule(**cfg)
    count = sum(
        1 for task, _ in rows if rule.include_in_progress or task.status == "pending"
    )
    if not count or log.create_time.date() != t.date():
        return False
    log.content = (
        f"您有 {count} 条{log.title.removesuffix('提醒')}待处理，是否现在查看？"
    )
    if quiet(rule, t):
        log.next_retry_time = t + timedelta(minutes=1)
    return True


def attempt(db, log, d, t):
    if log.status != "pending" or (log.next_retry_time and log.next_retry_time > t):
        return
    log.next_retry_time = None
    if log.related_type == "reception" and log.notification_type == "reception":
        task = db.get(Todo, log.related_id)
        if not task or task.status != "pending":
            log.status = "failed"
            log.error_message = "已停止：接待已结束或已接单"
            return
    if d.todo_ids:
        if not refresh_summary(db, log, d, t):
            log.status = "failed"
            log.error_message = "已停止：待办或策略已失效"
            return
        if log.next_retry_time:
            return
    policy = Policy(**read_setting(db, "policy", {}))
    if not d.urgent:
        recent = db.scalar(
            select(func.count())
            .select_from(Log)
            .where(
                Log.user_id == log.user_id,
                Log.channel == log.channel,
                Log.status == "sent",
                Log.send_time > t - timedelta(hours=1),
            )
        )
        if quiet(policy, t) or recent >= policy.hourly_limit:
            log.next_retry_time = t + timedelta(minutes=1)
            return
    if d.last_attempt:
        log.retry_count += 1
    d.last_attempt = t
    try:
        if log.channel != "system":
            d.simulated = int(external(log, d.event_key))
    except (ValueError, httpx.HTTPError) as exc:
        log.error_message = (
            "渠道未配置或未确认接收"
            if isinstance(exc, ValueError)
            else type(exc).__name__
        )
        if log.retry_count >= 3:
            log.status = "failed"
        else:
            log.next_retry_time = t + timedelta(minutes=(1, 5, 15)[log.retry_count])
        return
    log.status = "sent"
    log.send_time = t
    log.error_message = None


def receipt(db, ids):
    items = []
    for i in ids:
        log = db.get(Log, i)
        d = db.get(Delivery, i)
        items.append(
            {
                "log_id": i,
                "channel": log.channel,
                "send_status": log.status,
                "retry_count": log.retry_count,
                "mock": bool(d.simulated),
                "error": log.error_message,
                "next_retry_time": log.next_retry_time,
            }
        )
    states = {x["send_status"] for x in items}
    return {
        "log_id": ids[0],
        "send_status": states.pop() if len(states) == 1 else "partial",
        "retry_count": max(x["retry_count"] for x in items),
        "deliveries": items,
    }
