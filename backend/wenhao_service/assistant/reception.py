"""M2-13 channel inbox. M2-11 may supply the receiving agent via the service API."""

import asyncio
import hashlib
import os
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import Field, PositiveInt
from sqlalchemy import Column, DateTime, Integer, String, select

from shared.auth_client import verify_context

from ..main import admin, can_manage, ok, trusted, user
from ..models import Base, Setting, Todo, now
from ..quality_codex.models import Case, Chat, Evidence, Message
from ..quality_codex.schemas import Reply, Send
from ..quality_codex.service import clean, record, settings
from ..schemas.contracts import Change, Channel, Input, NewTodo, Notice
from ..services.notifications import enqueue, read_setting
from ..services.reminders import OPEN, change, register
from .knowledge import Faq, lookup


class Ticket(Base):
    __tablename__ = "wh_reception"
    sid = Column(String(64), primary_key=True)
    agent = Column(Integer, index=True)
    todo = Column(Integer)
    phase = Column(String(12), default="waiting")
    created = Column(DateTime)
    last = Column(DateTime)
    attempts = Column(Integer, default=0)


class Routing(Input):
    agents: list[PositiveInt] = Field(min_length=1, max_length=40)
    seconds: int = Field(default=30, ge=10, le=3600)
    repeats: int = Field(default=2, ge=0, le=10)
    channels: list[Channel] = Field(default=["system"], min_length=1, max_length=5)
    supervisor: PositiveInt | None = None


class Assign(Input):
    agent: PositiveInt


def route(db):
    return Routing(**read_setting(db, "reception", {"agents": [settings(db).reviewer]}))


def operator(ctx=user):
    identity = ctx["identity"]
    if not can_manage(identity) and not (
        "feedback.follow" in ctx["capabilities"] and "chat" in ctx["visible_modules"]
    ):
        raise HTTPException(403, "无接待权限")
    return identity


def signal(db, ticket, t, uid, title):
    cfg = route(db)
    ids = enqueue(
        db,
        Notice(
            user_id=uid,
            notification_type="reception",
            title=title,
            channels=cfg.channels,
            content="请打开接待台查看待接入会话。",
            target_url="/api/wenhao/web/#reception",
            related_type="reception",
            related_id=ticket.todo,
            idempotency_key=f"reception_{ticket.todo}_{uid}_{ticket.attempts}",
        ),
        t,
    )
    return ids


def request(db, chat, t, assignee=None):
    old = db.get(Ticket, chat.session_id)
    if old:
        return old
    cfg = route(db)
    if assignee and assignee not in cfg.agents:
        raise HTTPException(422, "接待人不在配置名单中")
    uid = assignee or cfg.agents[(chat.id - 1) % len(cfg.agents)]
    todo = register(
        db,
        NewTodo(
            assignee_id=uid,
            todo_type="reception",
            title="新咨询待接待",
            related_type="reception",
            related_id=chat.id,
            priority="high",
            due_time=t + timedelta(seconds=cfg.seconds),
            target_url="/api/wenhao/web/#reception",
        ),
        t,
    )
    ticket = Ticket(sid=chat.session_id, agent=uid, todo=todo.id, created=t, last=t)
    db.add(ticket)
    db.flush()
    signal(db, ticket, t, uid, "有新的人工接待请求")
    return ticket


def end(db, sid, t):
    ticket = db.get(Ticket, sid)
    if ticket:
        task = db.get(Todo, ticket.todo)
        if task and task.status in OPEN:
            change(db, task.id, Change(status="cancelled", confirmed=True), t)
        db.delete(ticket)


def remind(store, t):
    with store.write() as db:
        for ticket in db.scalars(select(Ticket).where(Ticket.phase == "waiting")):
            cfg = route(db)
            if (
                ticket.attempts >= cfg.repeats
                or (t - ticket.last).total_seconds() < cfg.seconds
            ):
                continue
            ticket.attempts += 1
            ticket.last = t
            signal(db, ticket, t, ticket.agent, "仍有咨询等待接待")
            if (
                ticket.attempts == cfg.repeats
                and cfg.supervisor
                and cfg.supervisor != ticket.agent
            ):
                signal(db, ticket, t, cfg.supervisor, "人工接待超时，请协调处理")
    store.drain(t)


def follow_up(store, sid, mid, question):
    """Only carry a single prior destination from the same visitor session."""
    if (
        len(question) > 48
        or re.search("德国|新加坡", question)
        or not re.search(
            r"^(那|还有|这个|这里|当地|上面)|(?:学费|签证|费用|申请|住宿|入学|条件|材料).{0,5}呢",
            question,
        )
    ):
        return question
    with store.session() as db:
        previous = db.scalars(
            select(Message.content)
            .where(Message.session_id == sid, Message.role == "user", Message.id < mid)
            .order_by(Message.id.desc())
            .limit(5)
        )
        for text in previous:
            destinations = set(re.findall("德国|新加坡", text))
            if destinations:
                return (
                    next(iter(destinations)) + question.lstrip("那")
                    if len(destinations) == 1
                    else question
                )
    return question


def answer(store, sid, mid, question, allowed):
    event = f"agent_{mid:08d}"
    parts = [
        s.strip()
        for s in re.split(r"[；;？?\n]|另外|还想问|同时", question)
        if s.strip()
    ]
    transfer = re.compile(
        r"(?:并且|并|请帮我|请|帮我|我要|我想)?(?:转人工|找人工|人工客服|人工服务|联系顾问|投诉)(?:客服)?"
    )
    explicit = any(
        transfer.search(p)
        and not re.search(
            r"(?:不想|不要|无需|不用|取消|暂不|不|如何|怎么|是否|可以).{0,5}(?:人工|顾问|投诉)|(?:人工|顾问).{0,5}(?:吗|么)",
            p,
        )
        for p in parts
    )
    extra = [text for p in parts if (text := transfer.sub("", p).strip("，,。 "))]
    if not explicit:
        extra = parts
    if (
        not explicit
        and os.getenv("WENHAO_AGENT_URL")
        and not store.demo
        and os.getenv("MOCK_BASE_SERVICES", "").lower() != "true"
    ):
        from ..quality_codex.router import agent_reply

        reply, audit = agent_reply(sid, mid, question)
        if reply:
            with store.write() as db:
                chat = db.scalar(select(Chat).where(Chat.session_id == sid))
                if (
                    chat
                    and chat.status == "active"
                    and not db.get(Ticket, sid)
                    and not db.scalar(
                        select(Evidence).filter_by(session_id=sid, event_id=event)
                    )
                ):
                    record(
                        db, chat, db.get(Case, sid), reply, settings(db), now(), audit
                    )
            return
    hit = (
        lookup(store, follow_up(store, sid, mid, extra[0] if extra else question))
        if not explicit or extra
        else None
    )
    with store.write() as db:
        from ..quality_codex.router import get

        chat, c = get(db, sid, allowed)
        if (
            chat.status != "active"
            or db.get(Ticket, sid)
            or db.scalar(select(Evidence).filter_by(session_id=sid, event_id=event))
        ):
            return
        text = hit["answer"] if hit else ""
        if hit and hit.get("faq_id"):
            row = db.get(Faq, hit["faq_id"])
            if not row or not row.status or clean(row.answer) != text:
                return
            row.hit_count += 1
        if explicit:
            request(db, chat, now())
            text += "\n已登记人工接待请求。请在这里补充问题，接待人员会在本会话回复。"
        if len(extra) > 1:
            text += "\n其余问题请依次确认并发送：" + "、".join(extra[1:])[:400]
        record(
            db,
            chat,
            c,
            Reply(
                event_id=event,
                content=text.strip()[:4000],
                source=hit["source"] if hit else "fallback",
                operator_id=settings(db).reviewer,
                citation=hit["citation"] if hit else "",
            ),
            settings(db),
            now(),
        )


def router(store):
    from ..quality_codex.router import detail, get, rows

    api = APIRouter(prefix="/api/wenhao", tags=["M2-13"])
    staff = Depends(operator)
    assigner = trusted("CHAT")

    def check(db, sid, identity):
        ticket = db.get(Ticket, sid)
        if not ticket or not (
            ticket.agent == identity["user_id"] or can_manage(identity)
        ):
            raise HTTPException(404, "未找到接待事项")
        return ticket

    def items(identity):
        with store.session() as db:
            q = (
                rows.join(Ticket, Ticket.sid == Chat.session_id)
                .add_columns(Ticket)
                .where(Chat.status == "active")
            )
            if not can_manage(identity):
                q = q.where(Ticket.agent == identity["user_id"])
            return [
                {
                    "id": a.session_id,
                    "name": clean(a.visitor_name),
                    "channel": c.channel,
                    "agent": b.agent,
                    "phase": b.phase,
                    "created": b.created,
                    "time": a.last_message_time,
                    "version": c.version,
                    "attempts": b.attempts,
                }
                for a, c, b in db.execute(q.order_by(Ticket.created.desc()))
            ]

    @api.get("/reception")
    def tickets(identity=staff):
        return ok(items(identity))

    @api.get("/reception/settings")
    def rules(uid=admin):
        with store.session() as db:
            return ok(route(db))

    @api.put("/reception/settings")
    def config(req: Routing, confirm: bool = False, uid=admin):
        if not confirm:
            return ok({"preview": req})
        with store.write() as db:
            db.merge(Setting(name="reception", value=req.model_dump(), updated_by=uid))
        return ok(req)

    @api.post("/chat-sessions/{sid}/handoff")
    def handoff(sid: str, req: Assign, _=assigner):
        with store.write() as db:
            chat, _case = get(db, sid)
            if chat.status != "active":
                raise HTTPException(409, "会话已结束")
            ticket = request(db, chat, now(), req.agent)
            return ok(
                {
                    "assignee_id": ticket.agent,
                    "todo_id": ticket.todo,
                    "phase": ticket.phase,
                }
            )

    @api.get("/reception/{sid}")
    def thread(sid: str, identity=staff):
        with store.session() as db:
            ticket = check(db, sid, identity)
            return ok(
                detail(db, *get(db, sid), False)
                | {"phase": ticket.phase, "agent": ticket.agent}
            )

    @api.post("/reception/{sid}/accept")
    def accept(sid: str, confirm: bool = False, identity=staff):
        with store.write() as db:
            ticket = check(db, sid, identity)
            chat, c = get(db, sid)
            if not confirm:
                return ok({"preview": clean(chat.visitor_name)})
            if ticket.phase != "waiting" and ticket.agent != identity["user_id"]:
                raise HTTPException(409, "已由其他客服接待")
            if ticket.phase == "waiting":
                ticket.agent = identity["user_id"]
                ticket.phase = "serving"
                change(
                    db,
                    ticket.todo,
                    Change(status="done", confirmed=True, assignee_id=ticket.agent),
                    now(),
                )
                record(
                    db,
                    chat,
                    c,
                    Reply(
                        event_id="agent_connected",
                        source="human",
                        operator_id=ticket.agent,
                        content="人工客服已接入，请问有什么可以帮您？",
                    ),
                    settings(db),
                    now(),
                )
            return ok({"phase": ticket.phase})

    @api.post("/reception/{sid}/finish")
    def finish(sid: str, confirm: bool = False, identity=staff):
        with store.write() as db:
            ticket = check(db, sid, identity)
            if ticket.phase != "serving" or ticket.agent != identity["user_id"]:
                raise HTTPException(409, "需要由当前接待人员结束")
            chat, c = get(db, sid)
            if not confirm:
                return ok({"preview": clean(chat.visitor_name)})
            chat.status = "closed"
            chat.close_time = now()
            c.version += 1
            end(db, sid, chat.close_time)
            return ok({"status": "closed"})

    @api.post("/reception/{sid}/messages")
    def reply(sid: str, req: Send, identity=staff):
        with store.write() as db:
            ticket = check(db, sid, identity)
            if ticket.phase != "serving" or ticket.agent != identity["user_id"]:
                raise HTTPException(403, "请先接待此会话")
            chat, c = get(db, sid)
            ev = record(
                db,
                chat,
                c,
                Reply(
                    content=req.content,
                    source="human",
                    operator_id=ticket.agent,
                    event_id="agent_h_"
                    + hashlib.sha256(req.event_id.encode()).hexdigest()[:36],
                ),
                settings(db),
                now(),
            )
            return ok({"blocked": bool(ev.blocked), "id": ev.message_id})

    @api.websocket("/reception-live")
    async def live(ws: WebSocket):
        await ws.accept()
        try:
            token = await asyncio.wait_for(ws.receive_text(), 5)
            previous = None
            for i in range(60):
                if i % 10 == 0:
                    identity = operator(
                        await asyncio.to_thread(verify_context, token, None, False)
                    )
                data = await asyncio.to_thread(items, identity)
                if data != previous:
                    await ws.send_json(
                        {"code": 0, "message": "ok", "data": {"refresh": True}}
                    )
                    previous = data
                await asyncio.sleep(2)
            await ws.close()
        except (HTTPException, TimeoutError):
            await ws.close(code=1008)
        except (WebSocketDisconnect, RuntimeError):
            return

    return api
