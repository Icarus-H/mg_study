import secrets
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, Response

from app.core.auth import current_user
from app.core.db import get_db
from app.core.security import digest
from app.schemas.portal import ActivateStudent, ButlerChat, Enroll, PortalChat, Register
from app.services import portal

router = APIRouter(tags=["官网与签约学籍"])
User = Annotated[dict, Depends(current_user)]
DB = Annotated[object, Depends(get_db, scope="function")]


@router.get("/portal/faqs")
def faqs(db: DB, category: str | None = None):
    return portal.list_faqs(db, category)


@router.post("/portal/register")
def register(data: Register, db: DB):
    return portal.register(db, data)


@router.post("/portal/activate-student")
def activate_student(data: ActivateStudent, db: DB, user: User):
    return portal.activate(db, user, data)


@router.post("/workbench/students/enroll")
def enroll(data: Enroll, db: DB, user: User):
    return portal.enroll(db, user, data)


@router.post("/portal/chat")
def chat(
    data: PortalChat,
    db: DB,
    response: Response,
    x_session_token: str = Header(""),
    portal_visitor: str = Cookie(""),
):
    if not x_session_token:
        portal_visitor = portal_visitor or secrets.token_hex(16)
        response.set_cookie(
            "portal_visitor",
            portal_visitor,
            max_age=86400,
            httponly=True,
            samesite="lax",
            path="/api/junqin/portal/chat",
        )
    return portal.chat(db, x_session_token, data, f"guest_{digest(portal_visitor)}")


@router.post("/portal/butler/chat")
def butler_chat(data: ButlerChat, user: User):
    return portal.butler_chat(user, data)
