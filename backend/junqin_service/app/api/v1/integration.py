from http.client import HTTPException as TransportError
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from pymysql.cursors import DictCursor
from pymysql.err import IntegrityError

from app.adapters import wechat
from app.adapters.base import DeliveryFailure
from app.core.auth import admin, current_user
from app.core.config import settings
from app.core.db import get_db
from app.repositories import integration as repo
from app.schemas.integration import Connector, FaultSetting, ManualSync, Reconciliation
from app.services import integration as service

router = APIRouter()
Db = Annotated[DictCursor, Depends(get_db, scope="function")]
User = Annotated[dict, Depends(current_user)]
ops = APIRouter(prefix="/integration", dependencies=[Depends(admin)], tags=["系统集成"])
mp = APIRouter(prefix="/wechat", tags=["公众号测试号"])


@ops.get("/health")
def health(db: Db):
    return service.health(db)


@ops.get("/logs")
def logs(
    db: Db,
    connector_code: Connector | None = None,
    limit: int = Query(100, ge=1, le=500),
):
    return repo.logs(db, connector_code, limit)


@ops.patch("/connectors/{code}")
def configure(code: Connector, body: FaultSetting, db: Db):
    row = repo.set_behavior(db, code, body)
    if not row:
        raise HTTPException(404, "未初始化该通道")
    return row


@ops.post("/sync")
def sync(body: ManualSync, db: Db):
    return service.manual_sync(db, body)


@ops.post("/reconcile")
def reconcile(db: Db, body: Reconciliation | None = None):
    return service.reconcile(db, body.connector_code if body else None)


@mp.get("/mode")
def mode():
    return {"mode": settings.wechat_mode}


def require_signature(signature: str, timestamp: str, nonce: str):
    if not wechat.signature_valid(signature, timestamp, nonce):
        raise HTTPException(403, "微信回调签名无效或未开启测试号")


@mp.get(
    "/callback",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_signature)],
)
def verify_callback(echostr: str):
    return echostr


@mp.post(
    "/callback",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_signature)],
)
def acknowledge_callback():
    # No user-supplied XML is executed as a business command.
    return "success"


def require_sandbox():
    if settings.wechat_mode != "WECHAT_SANDBOX":
        raise HTTPException(404, "未开启微信测试号")


@mp.post("/oauth/start", dependencies=[Depends(require_sandbox)])
def oauth_start(response: Response, user: User):
    try:
        url, cookie = wechat.authorization(user["user_id"])
    except DeliveryFailure as exc:
        raise HTTPException(503, str(exc)) from None
    response.set_cookie(
        "wechat_bind",
        cookie,
        max_age=300,
        secure=True,
        httponly=True,
        samesite="lax",
        path="/api/junqin/wechat/oauth/callback",
    )
    return {"url": url}


@mp.get("/oauth/callback", dependencies=[Depends(require_sandbox)])
def oauth_callback(code: str, state: str, db: Db, wechat_bind: str = Cookie("")):
    try:
        identity = wechat.exchange(wechat_bind, state, code)
    except (ValueError, TypeError, DeliveryFailure):
        raise HTTPException(400, "微信授权失效，请重新发起绑定") from None
    except (OSError, TransportError):
        raise HTTPException(502, "微信授权服务暂不可用") from None
    try:
        bound = repo.bind_wechat(db, *identity)
    except IntegrityError:
        bound = False
    if not bound:
        raise HTTPException(409, "微信身份已绑定或账号状态异常")
    response = RedirectResponse("/wechat_app/", status_code=303)
    response.delete_cookie("wechat_bind", path="/api/junqin/wechat/oauth/callback")
    return response


router.include_router(ops)
router.include_router(mp)
