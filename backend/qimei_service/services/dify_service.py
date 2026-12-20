"""仅隔离演示使用的 Dify 对话绑定。进程重启后必须重新绑定。"""
from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from threading import Lock
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from config import settings
from deps import AuthUser, _load_user, require_own_student
from exceptions import ApiError
from models import (
    StudentChatMessage,
    StudentInfo,
    StudentNotifyOutbox,
    SysUser,
)
from services import chat_service, complaint_service
from utils import now, to_iso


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


def _user_names(db: Session, user_ids: set[int]) -> dict[int, str]:
    if not user_ids:
        return {}
    rows = db.scalars(select(SysUser).where(SysUser.id.in_(user_ids))).all()
    return {row.id: (row.real_name or row.username or f"用户{row.id}") for row in rows}


def _confirmation(
    db: Session,
    user: AuthUser,
    *,
    session_id: int | None,
    message_id: int | None,
) -> dict[str, Any]:
    confirmed_at = to_iso(now())
    if message_id:
        message = db.get(StudentChatMessage, message_id)
        if message is not None and message.create_time:
            confirmed_at = to_iso(message.create_time)
    return {
        "operator_id": str(user.id),
        "operator_role": "student",
        "confirm_turn_id": f"session:{session_id or 0}:message:{message_id or 0}",
        "confirmed_at": confirmed_at,
    }


def _review_metadata(
    db: Session,
    user: AuthUser,
    student: StudentInfo,
    result: dict[str, Any],
    *,
    content: str,
    conversation_id: str,
) -> dict[str, Any] | None:
    """为写操作生成 EX-01 所需的真实范围、权限与确认说明。"""
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    intent = result.get("intent")

    if intent == "feedback_submit":
        complaint = data.get("complaint")
        if not isinstance(complaint, dict) or not complaint.get("id"):
            return None
        complaint_id = int(complaint["id"])
        outbox_rows = db.scalars(
            select(StudentNotifyOutbox)
            .where(
                StudentNotifyOutbox.related_type == "student_complaint",
                StudentNotifyOutbox.related_id == complaint_id,
            )
            .order_by(StudentNotifyOutbox.id)
        ).all()
        relations = {int(item["user_id"]): item["relation"] for item in complaint_service.staff_targets(db, student)}
        names = _user_names(db, {int(row.user_id) for row in outbox_rows if row.user_id})
        scope = [{
            "table": "student_complaint",
            "target_id": str(complaint_id),
            "purpose": "新增当前学生本人的投诉/反馈记录（含原始描述、分类摘要、会话与消息编号）",
        }]
        changes = [{
            "table": "student_complaint",
            "action": "insert",
            "target_id": str(complaint_id),
            "after": {
                "student_id": complaint.get("student_id"),
                "session_id": complaint.get("session_id"),
                "message_id": complaint.get("message_id"),
                "content": complaint.get("content") or content,
                "summary": complaint.get("summary"),
                "category": complaint.get("category"),
                "summary_source": complaint.get("summary_source"),
                "status": complaint.get("status"),
            },
        }]
        for row in outbox_rows:
            relation = relations.get(int(row.user_id), "服务团队成员")
            name = names.get(int(row.user_id), f"用户{row.user_id}")
            scope.append({
                "table": "student_notify_outbox",
                "target_id": str(row.id),
                "purpose": f"向{relation}{name}（user_id={row.user_id}）发送投诉处理通知",
            })
            changes.append({
                "table": "student_notify_outbox",
                "action": "insert",
                "target_id": str(row.id),
                "after": {
                    "user_id": row.user_id,
                    "notification_type": row.notification_type,
                    "title": row.title,
                    "related_type": row.related_type,
                    "related_id": row.related_id,
                },
            })
        payload = {
            "user_input": content,
            "candidate_reply": result.get("reply", ""),
            "language": result.get("language") or "auto",
            "conversation_id": conversation_id,
            "scope": scope,
            "permission_check": (
                f"当前登录用户为学生本人（user_id={user.id}，student_id={student.id}）；"
                "仅登记本人反馈；仅向该学生的班主任、服务团队成员及进度负责人发送通知；"
                "无跨学生或未授权表写入。"
            ),
            "confirmation": _confirmation(
                db, user,
                session_id=result.get("session_id"),
                message_id=complaint.get("message_id") or result.get("message_id"),
            ),
            "changes": changes,
            "write_performed": True,
        }
        return {
            "action_type": "student_complaint_submit",
            "operator_id": f"student:{user.id}",
            "target_table": "student_complaint",
            "target_id": str(complaint_id),
            "keywords": "投诉,退款,退费",
            "confidence_threshold": "0.85",
            "context_text": "",
            "payload": payload,
        }

    if intent == "profile_info":
        profile = data.get("profile_update")
        if not isinstance(profile, dict) or not profile.get("pending_confirmation") or not profile.get("profile_id"):
            return None
        fields = profile.get("fields") if isinstance(profile.get("fields"), dict) else {}
        before = profile.get("before") if isinstance(profile.get("before"), dict) else {}
        labels = "、".join(str(item) for item in (profile.get("updated") or []))
        after = dict(fields)
        after["confirmed_by_student"] = 0
        message_id = profile.get("message_id") or result.get("message_id")
        payload = {
            "user_input": content,
            "candidate_reply": result.get("reply", ""),
            "language": result.get("language") or "auto",
            "conversation_id": conversation_id,
            "scope": [{
                "table": "student_profile_detail",
                "target_id": str(profile["profile_id"]),
                "purpose": f"更新当前学生本人的待确认数字档案字段：{labels}",
            }],
            "permission_check": (
                f"当前登录用户为学生本人（user_id={user.id}，student_id={student.id}）；"
                "仅更新本人数字档案并标记为待本人确认；无越权写入。"
            ),
            "confirmation": _confirmation(
                db, user,
                session_id=result.get("session_id"),
                message_id=message_id,
            ),
            "changes": [{
                "table": "student_profile_detail",
                "action": "insert" if profile.get("created") else "update",
                "target_id": str(profile["profile_id"]),
                "before": before,
                "after": after,
            }],
            "write_performed": True,
        }
        return {
            "action_type": "student_profile_update",
            "operator_id": f"student:{user.id}",
            "target_table": "student_profile_detail",
            "target_id": str(profile["profile_id"]),
            "keywords": "档案,GPA,语言成绩,目标国家,目标专业",
            "confidence_threshold": "0.85",
            "context_text": "",
            "payload": payload,
        }

    return None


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
        if not user.is_student:
            raise ApiError("学生身份已变化，请重新绑定", code=4001, http_status=403)
        student = require_own_student(db, user)
        if student.id != item.student_id:
            raise ApiError("学生身份已变化，请重新绑定", code=4001, http_status=403)
        result = chat_service.handle_chat(db, user, content=content, session_id=item.session_id, language=language)
        item.session_id = result["session_id"]
        response = {"reply": result["reply"]}
        review = _review_metadata(
            db, user, student, result, content=content, conversation_id=conversation_id,
        )
        if review is not None:
            response["review"] = review
        return response
    finally:
        with _lock:
            item.busy = False
