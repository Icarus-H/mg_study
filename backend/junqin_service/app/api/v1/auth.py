from typing import Annotated

from fastapi import APIRouter, Depends, Header

from app.core.auth import allowed_actions, current_user, profile
from app.core.db import get_db
from app.repositories.accounts import session_user
from app.schemas.auth import DemoLogin, Login, Phone, Switch, Verify, VerifyContext
from app.services import auth

router = APIRouter(tags=["登录与身份"])


@router.get("/auth/options")
def options():
    return auth.demo_options()


@router.post("/auth/demo-login")
def demo_login(
    data: DemoLogin, db: Annotated[object, Depends(get_db, scope="function")]
):
    return auth.demo_login(db, data.role_code, data.portal_scope)


@router.post("/auth/sms/send")
def sms(data: Phone, db: Annotated[object, Depends(get_db, scope="function")]):
    return auth.send_sms(db, data.phone, data.scene)


@router.post("/auth/login")
def login(data: Login, db: Annotated[object, Depends(get_db, scope="function")]):
    return auth.login(db, data)


@router.post("/auth/logout", dependencies=[Depends(current_user)])
def logout(
    db: Annotated[object, Depends(get_db, scope="function")],
    x_session_token: str = Header(default=""),
):
    return auth.logout(db, x_session_token)


@router.post("/demo/switch-role")
def switch(data: Switch, db: Annotated[object, Depends(get_db, scope="function")]):
    return auth.switch(db, data.role_code)


@router.get("/auth/me")
def me(user: Annotated[dict, Depends(current_user)]):
    return user


@router.post("/auth/verify-context")
def verify_context(
    db: Annotated[object, Depends(get_db, scope="function")],
    data: VerifyContext | None = None,
    x_session_token: str = Header(default=""),
):
    data = data or VerifyContext()
    return auth.verify_context(
        db,
        data.session_token or x_session_token,
        data.required_permission,
        data.include_profile,
    )


@router.post("/internal/dify/verify-session")
def verify(
    data: Verify,
    db: Annotated[object, Depends(get_db, scope="function")],
    x_session_token: str = Header(default=""),
):
    user = session_user(db, data.session_token or x_session_token)
    if not user:
        return {
            "valid": False,
            "basic_profile": {},
            "visible_menus": [],
            "visible_modules": [],
            "capabilities": [],
            "allowed_actions": [],
        }
    context = profile(user)
    return {
        "valid": True,
        **context,
        "allowed_actions": allowed_actions(context["capabilities"]),
    }
