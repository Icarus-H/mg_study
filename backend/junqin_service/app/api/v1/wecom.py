"""企微回调、门户管理与移动工作台。回调业务在空回执发出后执行。"""

import base64
import hmac
from collections import OrderedDict
from threading import Lock
from time import monotonic
from typing import Annotated
from xml.etree import ElementTree as ET

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from app.adapters import wecom
from app.adapters.base import DeliveryFailure
from app.core.auth import current_user, require
from app.core.config import settings
from app.core.db import get_db, transaction
from app.schemas.wecom import MediaUpload, PresetList, TicketExchange
from app.services import wecom as bridge
from app.services import wecom_media as media
from app.services import wecom_portal as portal

router = APIRouter(prefix="/wecom", tags=["企业微信"])
DB = Annotated[object, Depends(get_db, scope="function")]
User = Annotated[dict, Depends(current_user)]
_seen = OrderedDict()
_lock = Lock()


def _duplicate(msg_id):
    with _lock:
        now = monotonic()
        expires = _seen.pop(msg_id, 0)
        _seen[msg_id] = expires if expires > now else now + 300
        if len(_seen) > 4096:
            _seen.popitem(last=False)
        return expires > now


class _MessageTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("企微回调不允许 DTD")


def _xml(data):
    return ET.fromstring(data, parser=ET.XMLParser(target=_MessageTree()))


def _decrypt(request, encrypted):
    params = request.query_params
    if not settings.wecom_enabled or not wecom.verify_signature(
        params.get("msg_signature"),
        params.get("timestamp"),
        params.get("nonce"),
        encrypted,
    ):
        raise HTTPException(403, "企微回调未启用或签名无效")
    try:
        return wecom.decrypt(encrypted)
    except ValueError:
        raise HTTPException(403, "企微回调解密失败") from None


@router.get("/mode")
def mode():
    return {"enabled": settings.wecom_enabled, "configured": wecom.configured()}


@router.get("/callback", response_class=PlainTextResponse)
def verify(request: Request, echostr: str = ""):
    return _decrypt(request, echostr)


@router.post("/callback", response_class=PlainTextResponse)
async def callback(request: Request, background: BackgroundTasks):
    try:
        envelope = _xml((await request.body()).decode())
        message = _xml(_decrypt(request, envelope.findtext("Encrypt")))
    except (ValueError, ET.ParseError):
        raise HTTPException(403, "企微回调格式错误") from None
    kind = message.findtext("MsgType", "").lower()
    agent = message.findtext("AgentID")
    event = message.findtext("Event", "").strip().lower()
    supported = kind in ("text", "image", "voice", "file") or (
        kind == "event" and event in ("click", "enter_agent")
    )
    if (supported or agent is not None) and agent != str(settings.wecom_agent_id):
        raise HTTPException(403, "企微应用不匹配")
    if not supported:
        return ""
    sender = message.findtext("FromUserName", "").strip()
    if not sender or sender.lower() == "@all" or "|" in sender or len(sender) > 64:
        raise HTTPException(403, "企微成员无效")
    if kind == "event":
        key = message.findtext("EventKey", "").strip()
        if not _duplicate((sender, event, key, message.findtext("CreateTime"))):
            background.add_task(bridge.handle_event, sender, event, key)
        return ""
    msg_id = message.findtext("MsgId", "").strip()
    content = message.findtext("Content" if kind == "text" else "MediaId", "").strip()
    if not msg_id or not content:
        raise HTTPException(403, "企微消息不完整")
    if _duplicate(msg_id):
        return ""
    if kind == "text":
        background.add_task(bridge.handle_text, sender, content)
    else:
        if kind == "image":
            filename = "image.jpg"
        elif kind == "voice":
            ext = message.findtext("Format", "").strip().lstrip(".") or "amr"
            filename = f"voice.{ext}"
        else:
            filename = (
                message.findtext("Title", "").strip()
                or message.findtext("FileName", "").strip()
            )
        background.add_task(bridge.handle_media, sender, kind, content, filename)
    return ""


@router.post("/h5-bridge/exchange")
def exchange(data: TicketExchange, db: DB):
    return bridge.exchange_h5_ticket(db, data.ticket)


@router.get("/portal")
def portal_preview(db: DB, user: User):
    return bridge.portal_preview(db, user)


def _actor(x_wecom_portal_token: str = Header(""), x_session_token: str = Header("")):
    token = settings.wecom_portal_api_token
    if token.strip() and hmac.compare_digest(
        token.encode(), x_wecom_portal_token.encode()
    ):
        return {"role_code": "admin", "user_id": "portal_api"}
    if not x_session_token:
        raise HTTPException(403, "请登录或提供有效的门户令牌")
    with transaction() as db:
        return current_user(db, x_session_token)


Actor = Annotated[dict, Depends(_actor)]


def _editor(actor: Actor):
    require(actor, "manager", "admin")
    return str(actor["user_id"])


Editor = Annotated[str, Depends(_editor)]


@router.get("/presets")
def presets(actor: Actor, role_code: str | None = None):
    if actor["role_code"] not in ("admin", "manager"):
        if role_code is not None and role_code != actor["role_code"]:
            raise HTTPException(403, "仅可查看本角色的预设问题")
        role_code = actor["role_code"]
    return portal.get_presets(role_code)


@router.put("/presets/{role_code}")
def replace_presets(
    role_code: str, data: PresetList | list[portal.Preset], editor: Editor
):
    return portal.replace_presets(
        role_code, data if isinstance(data, list) else data.items, editor
    )


@router.post("/presets/{role_code}/items")
def upsert_preset(role_code: str, data: portal.Preset, editor: Editor):
    return portal.upsert_preset(role_code, data, editor)


@router.delete("/presets/{role_code}/items/{item_id}")
def delete_preset(role_code: str, item_id: str, editor: Editor):
    return portal.delete_preset(role_code, item_id, editor)


@router.post("/presets/{role_code}/reset")
def reset_presets(role_code: str, editor: Editor):
    return portal.reset_presets(role_code)


@router.post("/menu/sync")
def sync_menu(actor: Actor):
    require(actor, "admin")
    try:
        wecom.sync_menu(portal.get_menu())
    except DeliveryFailure as exc:
        raise HTTPException(502, str(exc)) from None
    return {"synced": True}


def _with_url(item):
    return {**item, "download_url": media.download_url(item["file_id"])}


@router.post("/media/upload")
def upload(data: MediaUpload, user: User):
    max_bytes = settings.wecom_max_upload_mb * 1024 * 1024
    if len(data.data_base64) > ((max_bytes + 2) // 3) * 4:
        raise HTTPException(413, f"文件不能超过 {settings.wecom_max_upload_mb} MB")
    try:
        content = base64.b64decode(data.data_base64, validate=True)
    except ValueError:
        raise HTTPException(422, "材料编码无效，请重新选择文件") from None
    item = media.save_bytes(
        data.filename, content, data.content_type, user["user_id"], "h5", data.purpose
    )
    return _with_url(item)


@router.get("/media")
def recent(user: User):
    return [_with_url(item) for item in media.list_for_user(user["user_id"])]


@router.get("/media/{file_id}")
def download(file_id: str, sig: str | None = None, x_session_token: str = Header("")):
    if sig is not None or not x_session_token:
        if not media.verify_sig(file_id, sig):
            raise HTTPException(403, "下载签名无效")
        item, path = media.get_file(file_id)
    else:
        with transaction() as db:
            user = current_user(db, x_session_token)
        item, path = media.get_file(file_id)
        if user["role_code"] != "admin" and item["owner_user_id"] != user["user_id"]:
            raise HTTPException(403, "仅可下载本人的材料")
    return FileResponse(
        path,
        filename=item["filename"],
        media_type=item["content_type"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
