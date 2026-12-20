"""仅保存会话内最新预览，不向客户端暴露数据库中的待确认数据。"""

import json
import secrets

from fastapi import HTTPException

from app.core.security import digest


def save(db, session, action, item_id, data, chat=False):
    token = secrets.token_urlsafe(32)
    payload = {
        "chat": chat,
        "action": action,
        "id": item_id,
        "params": data,
        "digest": digest(token),
    }
    db.execute(
        """UPDATE sys_auth_session SET pending_action=%s,preview_expires=NOW()+INTERVAL 5 MINUTE
               WHERE session_token=%s AND revoked=0 AND expire_time>NOW()""",
        (json.dumps(payload, ensure_ascii=False), digest(session)),
    )
    if not db.rowcount:
        raise HTTPException(401, "请重新登录")
    return token


def cancel_chat(db, session):
    db.execute(
        """UPDATE sys_auth_session SET pending_action=NULL,preview_expires=NULL
           WHERE session_token=%s AND pending_action->>'$.chat'='true'""",
        (digest(session),),
    )


def chat_state(db, session):
    # Dify 可能通过另一个连接创建预览，调用前不能持有行锁。
    db.execute(
        """SELECT pending_action FROM sys_auth_session WHERE session_token=%s
               AND revoked=0 AND expire_time>NOW() AND preview_expires>NOW()
               AND pending_action->>'$.chat'='true'""",
        (digest(session),),
    )
    row = db.fetchone()
    return json.loads(row["pending_action"]) if row else None


def pending(db, session):
    db.execute(
        """SELECT pending_action FROM sys_auth_session WHERE session_token=%s
               AND revoked=0 AND expire_time>NOW() AND preview_expires>NOW() FOR UPDATE""",
        (digest(session),),
    )
    row = db.fetchone()
    if not row or not row["pending_action"]:
        raise HTTPException(409, "请重新预览并确认")
    return json.loads(row["pending_action"])


def consume(db, session, action, item_id, data, token, chat):
    saved = pending(db, session)
    if (
        saved["chat"] != chat
        or saved["action"] != action
        or saved["id"] != item_id
        or saved["params"] != data
        or (
            not chat
            and (
                not token or not secrets.compare_digest(saved["digest"], digest(token))
            )
        )
    ):
        raise HTTPException(409, "预览内容与本次操作不符，请重新确认")
    db.execute(
        "UPDATE sys_auth_session SET pending_action=NULL,preview_expires=NULL WHERE session_token=%s",
        (digest(session),),
    )
