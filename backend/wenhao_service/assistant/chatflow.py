"""Dify only gets a short-lived reference to one authenticated visitor turn."""

import hashlib
import hmac
import logging
import os
import time

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import select

from ..main import ok, trusted
from ..quality_codex.models import Case, Chat, Evidence, Message
from ..quality_codex.service import clean
from ..schemas.contracts import Input
from . import reception

logger = logging.getLogger(__name__)


class Turn(Input):
    ticket: str = Field(pattern=r"^[0-9]{1,20}\.[0-9]{1,12}\.[a-f0-9]{64}$")
    channel: str = Field(pattern=r"^(pc|mini|wechat|h5)$")


def signature(mid, expiry):
    key = os.environ.get("WENHAO_TURN_SECRET", "")
    if len(key) < 32:
        raise HTTPException(503, "未配置会话签名")
    payload = f"{mid}.{expiry}"
    return (
        payload
        + "."
        + hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()
    )


def response_for(db, sid, mid):
    return db.scalar(
        select(Evidence).filter_by(session_id=sid, event_id=f"agent_{mid:08d}")
    )


def dispatch(store, sid, mid, question):
    """If a callback times out, fall back to local processing with the same event id."""
    key = os.getenv("DIFY_WENHAO_CHAT_API_KEY")
    if not key or store.demo or os.getenv("MOCK_BASE_SERVICES", "").lower() == "true":
        return False
    with store.session() as db:
        channel = db.get(Case, sid).channel
    try:
        ticket = signature(mid, int(time.time()) + 90)
        value = httpx.post(
            os.environ["DIFY_BASE_URL"].rstrip("/") + "/chat-messages",
            headers={"Authorization": "Bearer " + key},
            json={
                "inputs": {"channel": channel, "ticket": ticket},
                "query": clean(question),
                "response_mode": "blocking",
                "user": "visitor-" + hashlib.sha256(sid.encode()).hexdigest()[:32],
            },
            timeout=35,
            trust_env=False,
        )
        value.raise_for_status()
    except (KeyError, HTTPException, httpx.HTTPError):
        logger.warning("客服 Chatflow 未确认，复核本地消息")
    with store.session() as db:
        return bool(response_for(db, sid, mid) or db.get(reception.Ticket, sid))


def router(store):
    api = APIRouter(prefix="/api/wenhao", tags=["M2-13"])
    access = trusted("CHATFLOW")

    @api.post("/chatflow/turns")
    def process(req: Turn, _=access):
        from ..quality_codex.router import safe

        mid, expiry, _sig = req.ticket.split(".")
        if int(expiry) < time.time() or not hmac.compare_digest(
            req.ticket, signature(mid, expiry)
        ):
            raise HTTPException(403, "消息凭据无效或已过期")
        mid = int(mid)
        with store.session() as db:
            msg = db.get(Message, mid)
            ev = db.get(Evidence, mid)
            if (
                not msg
                or not ev
                or msg.role != "user"
                or ev.source != "user"
                or ev.session_id != msg.session_id
            ):
                raise HTTPException(404, "找不到访客消息")
            sid = msg.session_id
            case = db.get(Case, sid)
            chat = db.scalar(select(Chat).filter_by(session_id=sid))
            if (
                not case
                or case.channel != req.channel
                or not chat
                or chat.status != "active"
            ):
                raise HTTPException(409, "渠道不匹配或会话已结束")
            text = msg.content
            if not response_for(db, sid, mid):
                if db.get(reception.Ticket, sid):
                    return ok(
                        {
                            "answer": "已进入人工接待，请在原会话中继续。",
                            "citation": "",
                            "phase": "human",
                        }
                    )
                if db.scalar(
                    select(Message.id).where(
                        Message.session_id == sid, Message.id > mid
                    )
                ):
                    raise HTTPException(409, "已有后续消息")
            else:
                text = None
        if text is not None:
            reception.answer(store, sid, mid, text, Chat.session_id == sid)
        with store.session() as db:
            ev = response_for(db, sid, mid)
            if not ev:
                raise HTTPException(409, "请刷新原会话")
            return ok(
                {
                    "answer": safe
                    if ev.blocked
                    else clean(db.get(Message, ev.message_id).content),
                    "citation": clean(ev.citation)
                    if not ev.blocked and ev.source in ("faq", "excerpt")
                    else "",
                    "phase": "human" if db.get(reception.Ticket, sid) else "assistant",
                }
            )

    return api
