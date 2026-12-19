from typing import Annotated

from fastapi import APIRouter, Depends, Header

from app.core.auth import current_user
from app.core.db import get_db
from app.schemas.dify import Chat, Command
from app.services import assistant

router = APIRouter(tags=["对话助手"])


@router.post("/internal/dify/execute")
def execute(
    body: Command,
    user: Annotated[dict, Depends(current_user)],
    db: Annotated[object, Depends(get_db, scope="function")],
    x_session_token: str = Header(""),
):
    return {
        "answer": assistant.command(
            db, user, x_session_token, body.action, body.params, body.query
        )
    }


@router.post("/dify/chat")
def proxy(
    body: Chat,
    user: Annotated[dict, Depends(current_user)],
    db: Annotated[object, Depends(get_db, scope="function")],
    x_session_token: str = Header(""),
):
    return assistant.chat(db, user, x_session_token, body)
