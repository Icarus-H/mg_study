import logging
import os
import re
import secrets
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import delete, select

from ..models import Setting, Todo
from ..schemas.contracts import Change, NewTodo, Notice
from ..services.notifications import enqueue, mask, read_setting
from ..services.reminders import OPEN, change, register
from .models import Annotation, Case, Chat, Evidence, Message
from .schemas import Reply, Settings

logger = logging.getLogger(__name__)
PAGE = "/api/wenhao/web/quality_codex/"
CONTACT = re.compile(r"(?:\+?86[- ]?)?1[3-9](?:[ -]?\d){9}|[\w.+-]+@[\w.-]+")
PROMISE = re.compile(
    r"(?:保证|包过|百分之百|100%|百分百|一定能).{0,8}(?:录取|下签|通过|能过|退费)|(?:签证|录取).{0,5}(?:包过|百分百|100%)"
)


def clean(text):
    return mask(CONTACT.sub("[联系方式已隐藏]", text or ""))


def settings(db):
    value = read_setting(db, "quality", None)
    if not value:
        raise HTTPException(503, "请先配置质检负责人和保存期限")
    return Settings(**value)


def detect(text, side, cfg):
    compact = re.sub(r"[\s，。！、,.-]", "", text).casefold()
    if side == "reply":
        if CONTACT.search(text):
            return "high", "回复包含联系方式"
        compact = re.sub(r"(?:无法|不能|不作|不|没有|未曾|不可|不会)保证", "", compact)
        if PROMISE.search(compact):
            return "high", "疑似违规承诺"
    for word in sorted(cfg.words, key=lambda w: w.level):
        term = re.sub(r"[\s，。！、,.-]", "", word.text).casefold()
        if word.enabled and word.side == side and term and term in compact:
            return word.level, "命中规则 · " + clean(word.text)
    return None, None


def audit(reply, sid):
    if not reply.primary_model:
        return None
    if os.getenv("MOCK_BASE_SERVICES", "").lower() == "true":
        logger.warning("[MOCK] 独立审计通过")
        return 1
    try:
        result = httpx.post(
            os.getenv(
                "WENHAO_AUDIT_URL", "http://127.0.0.1:8005/api/junjie/audit/check"
            ),
            json={
                "module_name": "M2_quality",
                "operator_id": reply.operator_id,
                "action_type": "db_write",
                "target_table": "chat_message",
                "primary_model": reply.primary_model,
                "payload": {
                    "session_id": sid,
                    "content": clean(reply.content),
                    "event_id": reply.event_id,
                    "source": reply.source,
                    "citation": clean(reply.citation),
                    "intent": clean(reply.intent),
                },
            },
            timeout=8,
            trust_env=False,
        )
        result.raise_for_status()
        body = result.json()
        data = body["data"]
        if (
            body["code"] != 0
            or data["audit_status"] != "approved"
            or not data["audit_model"].strip()
            or data["audit_model"].strip().casefold() == reply.primary_model.casefold()
            or int(data["audit_log_id"]) <= 0
        ):
            raise HTTPException(409, "独立审计未通过")
        return int(data["audit_log_id"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(503, "无法验证独立审计结果") from exc


def complete_todo(db, case, t, cancel=False):
    if case.todo_id and (todo := db.get(Todo, case.todo_id)) and todo.status in OPEN:
        change(
            db,
            todo.id,
            Change(status="cancelled" if cancel else "done", confirmed=True),
            t,
        )
    case.todo_id = None


def assign(db, case, cfg, stage, owner, t):
    complete_todo(db, case, t)
    case.stage, case.owner = stage, owner
    case.version += 1
    title = {"review": "会话待质检", "fix": "会话待整改", "verify": "整改待复核"}[stage]
    target = PAGE + "#" + case.session_id
    # Each transition needs its own event even when a correction is returned twice.
    event = Annotation(
        session_id=case.session_id,
        operator_id=owner,
        action="assigned_" + stage,
        create_time=t,
    )
    db.add(event)
    db.flush()
    fields = {
        "title": title,
        "related_type": "quality",
        "related_id": event.id,
        "target_url": target,
    }
    task = register(
        db,
        NewTodo(
            **fields,
            assignee_id=owner,
            todo_type="custom",
            due_time=t + timedelta(hours=cfg.deadline_hours),
            priority="high" if case.risk == "high" else "medium",
        ),
        t,
    )
    case.todo_id = task.id
    enqueue(
        db,
        Notice(
            **fields,
            user_id=owner,
            channels=cfg.channels,
            notification_type="quality",
            content="请进入会话质检工作台查看并处理。",
            idempotency_key=f"quality_{event.id}",
        ),
        t,
    )


def flag(db, case, cfg, reason, t):
    if reason not in case.reasons:
        case.reasons = [*case.reasons, reason]
    if case.stage in ("none", "done"):
        assign(db, case, cfg, "review", cfg.reviewer, t)


def record(db, chat, case, req, cfg, t, audit_id=None):
    reply = isinstance(req, Reply)
    sid = case.session_id
    old = db.scalar(select(Evidence).filter_by(session_id=sid, event_id=req.event_id))
    if old:
        if old.source != (req.source if reply else "user") or db.get(
            Message, old.message_id
        ).content != clean(req.content):
            raise HTTPException(409, "消息标识已使用")
        return old
    if chat.status != "active":
        raise HTTPException(409, "会话已结束")
    level, reason = detect(req.content, "reply" if reply else "user", cfg)
    msg = Message(
        session_id=sid,
        role="assistant" if reply else "user",
        content=clean(req.content),
        create_time=t,
    )
    ev = Evidence(
        session_id=sid,
        event_id=req.event_id,
        source="user",
        risk=level,
        reason=reason,
        blocked=int(reply and level == "high"),
        audit_id=audit_id,
    )
    if reply:
        msg.intent_code = clean(req.intent)[:64] or None
        msg.tokens_used = req.tokens
        msg.response_time_ms = req.latency
        ev.source = req.source
        ev.citation = clean(req.citation)[:255]
        ev.agent_id = req.operator_id
        if req.source == "human":
            case.human = 1
    db.add(msg)
    db.flush()
    ev.message_id = msg.id
    db.add(ev)
    chat.last_message_time = t
    case.version += 1
    if level:
        if case.risk != "high":
            case.risk = level
        flag(db, case, cfg, "高风险" if level == "high" else "敏感词", t)
    db.flush()
    return ev


def rate(db, case, cfg, req, t):
    if case.stars:
        raise HTTPException(409, "本次会话已评价")
    case.stars, case.resolved, case.feedback = (
        req.stars,
        req.resolved,
        clean(req.feedback),
    )
    case.version += 1
    if req.stars <= cfg.low:
        flag(db, case, cfg, "低评分", t)
    elif req.stars == 3 and case.stage == "none":
        case.sampled = 0


def review(db, case, cfg, req, uid, t, confirm):
    if case.version != req.version:
        raise HTTPException(409, "会话已更新，请刷新后重试")
    if req.message_id:
        msg = db.get(Message, req.message_id)
        if not msg or msg.session_id != case.session_id:
            raise HTTPException(404, "消息不存在")
    if req.action == "submit" and (case.stage != "fix" or case.owner != uid):
        raise HTTPException(409, "仅当前整改人可提交")
    if req.action == "finish" and case.stage not in ("review", "verify"):
        raise HTTPException(409, "当前不能办结")
    if req.action == "fix" and case.stage == "fix":
        raise HTTPException(409, "正在整改")
    if not confirm:
        return {
            "preview": req.model_copy(
                update={"note": clean(req.note), "category": clean(req.category)}
            ).model_dump()
        }
    db.add(
        Annotation(
            session_id=case.session_id,
            message_id=req.message_id,
            operator_id=uid,
            category=clean(req.category)[:48],
            note=clean(req.note),
            action=req.action,
            create_time=t,
        )
    )
    case.version += 1
    if req.action == "finish":
        complete_todo(db, case, t)
        case.stage = "done"
        case.owner = None
    elif req.action == "submit":
        assign(db, case, cfg, "verify", cfg.reviewer, t)
    elif req.action == "fix":
        assign(db, case, cfg, "fix", req.assignee, t)
    return {"stage": case.stage}


def maintain(store, t, manual=False):
    from ..assistant.reception import end

    # Only operate on our explicitly registered sessions, never the entire chat table.
    counts = {"timeout": 0, "sampled": 0, "expired": 0}
    with store.write() as db:
        if not db.get(Setting, "quality"):
            return counts
        cfg = settings(db)
        rows = select(Chat, Case).join(Case, Chat.session_id == Case.session_id)
        idle = Chat.last_message_time <= t - timedelta(minutes=cfg.idle_minutes)
        for chat, case in db.execute(
            rows.where(Chat.status == "active", idle).limit(500)
        ):
            end(db, chat.session_id, t)
            chat.status = "timeout"
            chat.close_time = t
            case.version += 1
            counts["timeout"] += 1
        day = t.date().isoformat()
        due = (
            t.strftime("%H:%M") >= cfg.at
            and read_setting(db, "quality_day", {}).get("day") != day
        )
        if not (manual or due):
            return counts
        closed = rows.where(Chat.status != "active")
        if due:
            minimum = min(cfg.days, cfg.marked_days, cfg.high_days)
            marked = (
                select(Annotation.id)
                .where(
                    Annotation.session_id == Case.session_id,
                    Annotation.message_id.is_not(None),
                )
                .exists()
            )
            for chat, case, has_marks in db.execute(
                closed.add_columns(marked).where(
                    Chat.close_time <= t - timedelta(days=minimum)
                )
            ):
                days = (
                    cfg.high_days
                    if case.risk == "high"
                    else cfg.marked_days
                    if has_marks
                    else cfg.days
                )
                if chat.close_time > t - timedelta(days=days):
                    continue
                complete_todo(db, case, t, True)
                for model in (Annotation, Evidence, Message):
                    db.execute(delete(model).where(model.session_id == case.session_id))
                db.delete(case)
                db.delete(chat)
                counts["expired"] += 1
            db.merge(
                Setting(name="quality_day", value={"day": day}, updated_by=cfg.reviewer)
            )
        if cfg.enabled or manual:
            fallback = (
                select(Evidence.message_id)
                .where(
                    Evidence.session_id == Case.session_id,
                    Evidence.source == "fallback",
                )
                .exists()
            )
            for _, case, miss in db.execute(
                closed.add_columns(fallback).where(Case.sampled == 0)
            ):
                case.sampled = 1
                pct = max(
                    cfg.sample,
                    cfg.human_sample if case.human else 0,
                    cfg.fallback_sample if miss else 0,
                )
                if case.stage == "none" and (
                    case.stars == 3 or secrets.randbelow(100) < pct
                ):
                    flag(db, case, cfg, "抽样质检", t)
                    counts["sampled"] += 1
    return counts
