"""仅隔离演示使用的 Dify 对话绑定。进程重启后必须重新绑定。"""
from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from threading import Lock

from sqlalchemy.orm import Session

from config import settings
from deps import AuthUser, _load_user, require_own_student
from exceptions import ApiError
from services import chat_service


@dataclass
class _Binding:
    user_id: int
    student_id: int
    redeem_by: int
    expires_at: int
    conversation: tuple[str, str] | None = None
    session_id: int | None = None
    busy: bool = False


_bindings: dict[bytes, _Binding] = {}
_lock = Lock()


def _require_demo() -> None:
    if not (settings.dify_demo_enabled and settings.dev_login_enabled and settings.mock_base_services
            and len(settings.dify_api_key) >= 32):
        raise ApiError("Dify 隔离演示未启用", code=4001, http_status=403)


def _prune(now: int) -> None:
    for key, item in list(_bindings.items()):
        if now >= item.expires_at or (item.conversation is None and now >= item.redeem_by):
            del _bindings[key]


def issue(db: Session, user: AuthUser, login_expiry: int) -> dict:
    _require_demo()
    now = int(time.time())
    if not user.is_student or login_expiry <= now:
        raise ApiError("请先使用有效的演示学生账号登录", code=4001, http_status=401)
    student = require_own_student(db, user)
    code = secrets.token_urlsafe(32)
    expires = min(login_expiry, now + 900)
    redeem_by = min(expires, now + 90)
    with _lock:
        _prune(now)
        if len(_bindings) >= 1024:
            raise ApiError("演示会话已满，请稍后再试", code=4001, http_status=429)
        _bindings[hashlib.sha256(code.encode()).digest()] = _Binding(user.id, student.id, redeem_by, expires)
    return {"binding_code": code, "redeem_by": redeem_by, "expires_at": expires}


def send(db: Session, authorization: str, code: str, dify_user: str, conversation_id: str, content: str,
         language: str | None = None) -> dict:
    _require_demo()
    expected = "Bearer " + settings.dify_api_key
    if not secrets.compare_digest(authorization.encode(), expected.encode()):
        raise ApiError("工作流认证失败", code=4001, http_status=401)
    if not all(v.strip() and len(v) <= 128 for v in (code, dify_user, conversation_id)):
        raise ApiError("缺少有效的工作流会话信息", code=4001, http_status=400)
    if not content.strip() or len(content.strip()) > 2000:
        raise ApiError("消息长度应为 1 至 2000 字", code=4001, http_status=400)
    pair = (dify_user, conversation_id)
    key = hashlib.sha256(code.encode()).digest()
    with _lock:
        _prune(int(time.time()))
        item = _bindings.get(key)
        if item is None or item.conversation not in (None, pair):
            raise ApiError("绑定无效或已到期，请重新绑定", code=4001, http_status=403)
        if item.conversation is None:
            if any(b.conversation and b.conversation[1] == conversation_id for b in _bindings.values()):
                raise ApiError("请新建 Dify 对话后再绑定", code=4001, http_status=409)
            item.conversation = pair
        if item.busy:
            raise ApiError("上一轮仍在处理，请稍后再试", code=4001, http_status=409)
        item.busy = True
    try:
        # 每轮重查账号与档案。外部用户编号、对话编号均不能指定本地用户或会话。
        user = _load_user(db, item.user_id)
        if not user.is_student or require_own_student(db, user).id != item.student_id:
            raise ApiError("学生身份已变化，请重新绑定", code=4001, http_status=403)
        result = chat_service.handle_chat(db, user, content=content, session_id=item.session_id, language=language)
        item.session_id = result["session_id"]
        return {"reply": result["reply"]}
    finally:
        with _lock:
            item.busy = False
