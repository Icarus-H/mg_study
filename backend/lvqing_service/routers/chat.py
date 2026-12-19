"""客服对话路由（M2-04/05/06/09/10/11/14）。"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from ..deps import get_db, ok
from ..models import ChatMessage, ChatSession
from ..schemas import ChatRequest
from ..utils import mask_text, now_shanghai

router = APIRouter(prefix="/api/lvqing/chat", tags=["客服对话"])


@router.post("/message")
def chat_message(req: ChatRequest, request: Request, db: Session = Depends(get_db)):
    chat = request.app.state.chat
    session_id = (req.session_id or uuid.uuid4().hex[:32]).strip()
    result = chat.handle_message(
        db,
        session_id,
        req.message,
        user_id=req.user_id,
        channel=req.channel,
    )
    return ok(result)


@router.get("/history/{session_id}")
def chat_history(
    session_id: str,
    request: Request,
    limit: int = Query(default=30, ge=1, le=200),
):
    messages = request.app.state.chat.get_history(session_id, limit)
    source = "memory"
    if not messages:
        source = "database"
        db = request.app.state.database.session()
        try:
            rows = (
                db.query(ChatMessage)
                .filter(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.id.desc())
                .limit(limit)
                .all()
            )
            rows.reverse()
            messages = [
                {
                    "role": r.role,
                    "content": mask_text(r.content),
                    "intent_code": r.intent_code,
                    "create_time": r.create_time.isoformat(sep=" ", timespec="seconds")
                    if r.create_time
                    else None,
                }
                for r in rows
            ]
        finally:
            db.close()
    return ok({"session_id": session_id, "messages": messages, "source": source})


@router.delete("/session/{session_id}")
def chat_reset(session_id: str, request: Request):
    chat = request.app.state.chat
    chat.reset_session(session_id)
    db = request.app.state.database.session()
    try:
        sess = (
            db.query(ChatSession)
            .filter(ChatSession.session_id == session_id)
            .first()
        )
        closed = False
        if sess is not None and sess.status == "active":
            sess.status = "closed"
            sess.close_time = now_shanghai()
            db.commit()
            closed = True
        return ok({"session_id": session_id, "closed": closed})
    finally:
        db.close()
