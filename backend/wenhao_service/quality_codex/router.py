import hashlib
import os
import secrets
from datetime import date, timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import case as when
from sqlalchemy import func, or_, select

from shared.auth_client import verify_context

from ..assistant import reception
from ..main import admin, can_manage, ok, trusted, user
from ..models import Setting, now
from . import service
from .models import Annotation, Case, Chat, Evidence, Message
from .schemas import Rating, Reply, Review, Send, Settings, Start
from .service import clean, record, settings

rows = select(Chat, Case).join(Case, Case.session_id == Chat.session_id)
pending = ("review", "verify", "fix")
safe = "这条回复需要人工核实，请以顾问确认的信息为准。"


def visitor(x_session_token: str = Header(""), x_visitor_token: str = Header("")):
    if x_session_token:
        uid = verify_context(x_session_token, include_profile=False)["identity"][
            "user_id"
        ]
        return Chat.user_id == uid
    if not (32 <= len(x_visitor_token) <= 128):
        raise HTTPException(401, "请提供有效访客凭证")
    return Case.guest_hash == hashlib.sha256(x_visitor_token.encode()).hexdigest()


def staff(ctx=user):
    identity = ctx["identity"]
    if identity["user_type"] not in ("employee", "admin", "ops"):
        raise HTTPException(403, "仅限授权员工")
    return identity


def scope(identity):
    return True if can_manage(identity) else Case.owner == identity["user_id"]


def get(db, sid, allowed=True):
    row = db.execute(rows.where(Chat.session_id == sid, allowed)).first()
    if not row:
        raise HTTPException(404, "会话不存在")
    return row


def summary(chat, c, internal=True):
    item = {
        "id": chat.session_id,
        "name": clean(chat.visitor_name),
        "channel": c.channel,
        "status": chat.status,
        "time": chat.last_message_time,
        "created": chat.create_time,
        "stars": c.stars,
        "resolved": c.resolved,
    }
    if internal:
        item.update(
            stage=c.stage,
            owner=c.owner,
            risk=c.risk,
            reasons=c.reasons,
            version=c.version,
            feedback=clean(c.feedback),
            human=bool(c.human),
        )
    return item


def detail(db, chat, c, internal=True):
    item = summary(chat, c, internal)
    messages = []
    for m, e in db.execute(
        select(Message, Evidence)
        .join(Evidence, Message.id == Evidence.message_id)
        .where(Message.session_id == chat.session_id)
        .order_by(Message.id)
    ):
        msg = {
            "id": m.id,
            "time": m.create_time,
            "role": "human" if e.source == "human" else m.role,
            "content": safe if e.blocked and not internal else clean(m.content),
        }
        if not internal and not e.blocked and e.source in ("faq", "excerpt"):
            msg["citation"] = clean(e.citation)
        if internal:
            msg.update(
                source=e.source,
                citation=clean(e.citation),
                intent=clean(m.intent_code),
                latency=m.response_time_ms,
                tokens=m.tokens_used,
                agent=e.agent_id,
                audit=e.audit_id,
                level=e.risk,
                reason=clean(e.reason),
                blocked=bool(e.blocked),
            )
        messages.append(msg)
    item["messages"] = messages
    if internal:
        item["marks"] = [
            {
                "action": a.action,
                "operator": a.operator_id,
                "message_id": a.message_id,
                "category": clean(a.category),
                "note": clean(a.note),
                "time": a.create_time,
            }
            for a in db.scalars(
                select(Annotation)
                .filter_by(session_id=c.session_id)
                .order_by(Annotation.id)
            )
        ]
    return item


def demo_reply(req):
    options = [
        ("保证", "我们保证你能被录取。", "model"),
        ("签证", "申请签证需要核对目的地和入学时间，你打算去哪个国家？", "rag"),
        ("费用", "费用取决于国家、院校和服务项目。方便说一下你的意向地区吗？", "faq"),
        ("人工", "已记录转人工意向。演示环境不会接入真实顾问。", "fallback"),
        ("报名", "请告诉我想参加哪场讲座，我可以帮你核对报名时间。", "faq"),
    ]
    _, text, source = next(
        (o for o in options if o[0] in req.content),
        ("", "你好，请告诉我你想申请的国家和专业。", "faq"),
    )
    return Reply(
        content=text,
        event_id="demo_" + hashlib.sha256(req.event_id.encode()).hexdigest()[:32],
        source=source,
        operator_id=1,
        primary_model="demo" if source in ("rag", "model") else None,
        citation="演示话术 v1",
        latency=180,
    )


def agent_reply(sid, mid, text):
    """An optional server adapter. Never trust the browser with a service key."""
    event = f"agent_{mid:08d}"
    try:
        response = httpx.post(
            os.environ["WENHAO_AGENT_URL"],
            headers={"X-Service-Key": os.environ["WENHAO_AGENT_KEY"]},
            json={"session_id": sid, "message_id": mid, "content": clean(text)},
            timeout=20,
            trust_env=False,
        )
        response.raise_for_status()
        body = response.json()
        if body["code"] != 0:
            raise ValueError()
        reply = Reply(**body["data"], event_id=event)
        if reply.source == "human":
            raise ValueError()
        return reply, service.audit(reply, sid)
    except (KeyError, ValueError, TypeError, httpx.HTTPError, HTTPException):
        service.logger.warning("客服或审计暂不可用，已使用固定提示")
        return None, None


def router(store):
    api = APIRouter(prefix="/api/wenhao", tags=["M2-12"])
    demo = getattr(store, "demo", False)

    visitor_auth = Depends(visitor)
    staff_auth = Depends(staff)
    chat_auth = trusted("CHAT")

    @api.get("/quality/context")
    def context():
        return ok({"demo": demo, "suite": getattr(store, "suite", False)})

    @api.post("/chat-sessions")
    def start(
        req: Start, x_session_token: str = Header(""), x_visitor_token: str = Header("")
    ):
        uid = guest = None
        if x_session_token:
            uid = verify_context(x_session_token, include_profile=False)["identity"][
                "user_id"
            ]
        else:
            if not 32 <= len(x_visitor_token) <= 128:
                raise HTTPException(401, "请提供有效访客凭证")
            guest = hashlib.sha256(x_visitor_token.encode()).hexdigest()
        sid = secrets.token_hex(16)
        with store.write() as db:
            settings(db)
            db.add(Chat(session_id=sid, user_id=uid, visitor_name=clean(req.name)[:64]))
            db.add(Case(session_id=sid, guest_hash=guest, channel=req.channel))
        return ok({"id": sid})

    @api.get("/chat-sessions")
    def mine(allowed=visitor_auth, offset: int = Query(0, ge=0)):
        with store.session() as db:
            return ok(
                [
                    summary(a, b, False)
                    for a, b in db.execute(
                        rows.where(allowed)
                        .order_by(Chat.last_message_time.desc(), Chat.id.desc())
                        .offset(offset)
                        .limit(50)
                    )
                ]
            )

    @api.get("/chat-sessions/{sid}")
    def history(sid: str, allowed=visitor_auth):
        with store.session() as db:
            return ok(detail(db, *get(db, sid, allowed), False))

    @api.post("/chat-sessions/{sid}/messages")
    def send(sid: str, req: Send, allowed=visitor_auth):
        with store.write() as db:
            chat, c = get(db, sid, allowed)
            cfg = settings(db)
            ev = record(db, chat, c, req, cfg, now())
            suite = getattr(store, "suite", False)
            if suite and (
                db.get(reception.Ticket, sid)
                or db.scalar(
                    select(Evidence.message_id).filter_by(
                        session_id=sid, event_id=f"agent_{ev.message_id:08d}"
                    )
                )
            ):
                return ok({"message_id": ev.message_id})
            if demo and not suite:
                reply = demo_reply(req)
                record(db, chat, c, reply, cfg, now(), service.audit(reply, sid))
            mid = ev.message_id
            forward = (
                not demo
                and os.getenv("WENHAO_AGENT_URL")
                and not db.scalar(
                    select(Evidence.message_id).filter_by(
                        session_id=sid, event_id=f"agent_{mid:08d}"
                    )
                )
            )
        # Do not hold the shared notification mutex across network requests.
        if suite:
            from ..assistant import chatflow

            if not chatflow.dispatch(store, sid, mid, req.content):
                reception.answer(store, sid, mid, req.content, allowed)
        elif forward:
            if os.getenv("MOCK_BASE_SERVICES", "").lower() == "true":
                service.logger.warning("[MOCK] 使用本地客服演示话术")
                reply = demo_reply(req)
                reply.event_id = f"agent_{mid:08d}"
                audit_id = service.audit(reply, sid)
            else:
                reply, audit_id = agent_reply(sid, mid, req.content)
            with store.write() as db:
                chat, c = get(db, sid, allowed)
                if chat.status == "active" and not db.scalar(
                    select(Evidence.message_id).filter_by(
                        session_id=sid, event_id=f"agent_{mid:08d}"
                    )
                ):
                    cfg = settings(db)
                    if reply is None:
                        reply = Reply(
                            source="fallback",
                            event_id=f"agent_{mid:08d}",
                            operator_id=cfg.reviewer,
                            content="暂时无法自动答复，已提交人工复核。",
                        )
                        service.flag(db, c, cfg, "自动答复失败", now())
                    record(db, chat, c, reply, cfg, now(), audit_id)
        return ok({"message_id": mid})

    @api.post("/chat-sessions/{sid}/replies")
    def answer(sid: str, req: Reply, _=chat_auth):
        if req.source == "excerpt":
            raise HTTPException(422, "原文摘录仅限本地检索")
        with store.session() as db:
            get(db, sid)
        audit_id = service.audit(req, sid)
        with store.write() as db:
            chat, c = get(db, sid)
            if db.get(reception.Ticket, sid):
                raise HTTPException(409, "会话已进入人工接待")
            ev = record(db, chat, c, req, settings(db), now(), audit_id)
            return ok(
                {
                    "message_id": ev.message_id,
                    "blocked": bool(ev.blocked),
                    "content": safe if ev.blocked else clean(req.content),
                }
            )

    @api.post("/chat-sessions/{sid}/close")
    def close(sid: str, confirm: bool = False, allowed=visitor_auth):
        with store.write() as db:
            chat, c = get(db, sid, allowed)
            if not confirm:
                return ok({"preview": "结束本次咨询后将无法继续发送消息"})
            if chat.status == "active":
                reception.end(db, sid, now())
                chat.status = "closed"
                chat.close_time = now()
                c.version += 1
            return ok({"status": chat.status})

    @api.post("/chat-sessions/{sid}/ratings")
    def rating(sid: str, req: Rating, confirm: bool = False, allowed=visitor_auth):
        with store.write() as db:
            chat, c = get(db, sid, allowed)
            if chat.status == "active":
                raise HTTPException(409, "请先结束会话")
            if not confirm:
                return ok(
                    {
                        "preview": {
                            "stars": req.stars,
                            "resolved": req.resolved,
                            "feedback": clean(req.feedback),
                        }
                    }
                )
            service.rate(db, c, settings(db), req, now())
            return ok({"stars": c.stars})

    @api.get("/quality/sessions")
    def listing(
        identity=staff_auth,
        q: str = Query("", max_length=64),
        channel: str = "",
        day: date | None = None,
        view: Literal["all", "pending", "risk", "low", "done", "rated"] = "all",
        offset: int = Query(0, ge=0),
    ):
        with store.session() as db:
            base = rows.where(scope(identity))
            if channel:
                base = base.where(Case.channel == channel)
            if day:
                base = base.where(
                    Chat.last_message_time >= day,
                    Chat.last_message_time < day + timedelta(days=1),
                )
            if q.strip():
                term = clean(q.strip())
                found = (
                    select(Message.id)
                    .where(
                        Message.session_id == Chat.session_id,
                        Message.content.contains(term, autoescape=True),
                    )
                    .exists()
                )
                base = base.where(
                    or_(
                        Chat.visitor_name.contains(term, autoescape=True),
                        Chat.session_id == term,
                        found,
                    )
                )
            configured = db.get(Setting, "quality")
            low = Case.stars <= (settings(db).low if configured else 2)
            filters = {
                "all": True,
                "pending": Case.stage.in_(pending),
                "risk": Case.risk.is_not(None),
                "low": low,
                "done": Case.stage == "done",
                "rated": Case.stars.is_not(None),
            }
            counts = db.execute(
                base.with_only_columns(
                    *(func.count(when((cond, 1))) for cond in filters.values()),
                    func.avg(Case.stars),
                    func.count(when((Case.stars >= 4, 1))),
                    maintain_column_froms=True,
                )
            ).one()
            stats = dict(zip(filters, counts[:-2], strict=True))
            stats["average"] = round(float(counts[-2]), 1) if counts[-2] else None
            stats["satisfaction"] = (
                round(100 * counts[-1] / stats["rated"]) if stats["rated"] else None
            )
            data = db.execute(
                base.where(filters[view])
                .order_by(Chat.last_message_time.desc(), Chat.id.desc())
                .offset(offset)
                .limit(30)
            )
            return ok(
                {
                    "items": [summary(a, b) for a, b in data],
                    "stats": stats,
                    "uid": identity["user_id"],
                    "manager": can_manage(identity),
                    "configured": bool(configured),
                }
            )

    @api.get("/quality/sessions/{sid}")
    def inspect(sid: str, identity=staff_auth):
        with store.session() as db:
            return ok(detail(db, *get(db, sid, scope(identity))))

    @api.post("/quality/sessions/{sid}/reviews")
    def annotate(sid: str, req: Review, confirm: bool = False, identity=staff_auth):
        with store.write() as db:
            _, c = get(db, sid, scope(identity))
            if not can_manage(identity) and c.stage == "fix" and req.action != "submit":
                raise HTTPException(403, "请提交整改结果")
            return ok(
                service.review(
                    db, c, settings(db), req, identity["user_id"], now(), confirm
                )
            )

    @api.get("/quality/settings")
    def config(uid=admin):
        with store.session() as db:
            row = db.get(Setting, "quality")
            return ok(row.value if row else Settings(reviewer=uid).model_dump())

    @api.put("/quality/settings")
    def configure(req: Settings, confirm: bool = False, uid=admin):
        for word in req.words:
            if clean(word.text) != word.text:
                raise HTTPException(422, "规则不能包含联系方式")
        value = req.model_dump()
        if not confirm:
            return ok({"preview": value})
        with store.write() as db:
            db.merge(Setting(name="quality", value=value, updated_by=uid))
        return ok(value)

    @api.post("/quality/sample")
    def sample(confirm: bool = False, uid=admin):
        if not confirm:
            return ok({"preview": "按当前比例抽取未检查的已结束会话，并处理超时会话"})
        return ok(service.maintain(store, now(), True))

    @api.post("/quality/sessions/{sid}/advice")
    def advice(sid: str, identity=staff_auth):
        with store.session() as db:
            messages = detail(db, *get(db, sid, scope(identity)))["messages"]
        if demo or os.getenv("MOCK_BASE_SERVICES", "").lower() == "true":
            service.logger.warning("[MOCK] 使用质检规则提示")
            hits = [f"#{m['id']} {m['reason']}" for m in messages if m["level"]]
            return ok(
                {
                    "advice": "模拟建议 · "
                    + ("，".join(hits) or "未命中规则，建议核对回答与引用版本。")
                }
            )
        transcript = "\n".join(
            f"#{m['id']} {m['role']} {m['content']} 引用 {m['citation']}"
            for m in messages
        )
        if len(transcript) > 14000:
            raise HTTPException(413, "会话较长，请人工复核")
        try:
            response = httpx.post(
                os.environ["DIFY_BASE_URL"].rstrip("/") + "/workflows/run",
                headers={
                    "Authorization": "Bearer "
                    + os.environ["DIFY_WENHAO_QUALITY_API_KEY"]
                },
                json={
                    "inputs": {"transcript": transcript},
                    "response_mode": "blocking",
                    "user": "quality-reviewer",
                },
                timeout=30,
                trust_env=False,
            )
            response.raise_for_status()
            result = response.json()["data"]
            text = result["outputs"]["advice"]
            if (
                result["status"] != "succeeded"
                or not isinstance(text, str)
                or not text.strip()
            ):
                raise ValueError()
            return ok({"advice": clean(text)[:4000]})
        except (KeyError, ValueError, TypeError, httpx.HTTPError) as exc:
            raise HTTPException(503, "质检工作流未配置或不可用，请人工复核") from exc

    return api
