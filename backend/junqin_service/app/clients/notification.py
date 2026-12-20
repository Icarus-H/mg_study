"""M0-08 writes a local receipt and delegates network I/O to the outbox worker."""

import logging
from typing import Literal
from uuid import uuid4

from app.core.config import settings
from app.repositories.clean import clean
from app.repositories.integration import insert_notification
from app.services.integration import enqueue


def notify(
    db,
    user_id: int,
    title: str,
    content: str,
    related_type: str,
    related_id: int | None,
    channel: Literal["system", "wechat", "sms", "email", "wecom"] = "wechat",
    target_url: str | None = None,
    notification_type: str = "business",
) -> int:
    payload = {
        "user_id": user_id,
        "title": clean(title),
        "content": clean(content),
        "related_type": related_type,
        "related_id": related_id,
        "channel": channel,
        "target_url": target_url,
        "notification_type": notification_type,
    }
    routes = {"wechat": "wechat_mp", "email": "sms_email", "sms": "sms_email"}
    if settings.wecom_enabled:
        routes["wecom"] = "wechat_mp"
    if not settings.mock_base_services:
        # 仅写俊钦队列，提交后由 worker 调通知中心，重试沿用同一个幂等键。
        payload["channels"] = [payload.pop("channel")]
        if not target_url or not target_url.strip():
            payload.pop("target_url")
        if not related_id or related_id <= 0:
            payload.pop("related_id")
        return enqueue(
            db,
            routes.get(channel, "wechat_mp"),
            "remote_notify",
            payload.get("related_id", 0),
            "notify",
            payload,
            uuid4().hex,
        )
    logging.getLogger("uvicorn.error").info("[MOCK] 通知 %s %s", channel, related_type)
    connector = routes.get(channel)
    notification_id = insert_notification(db, payload, pending=bool(connector))
    if connector:
        enqueue(db, connector, "notification_log", notification_id, "notify", payload)
    return notification_id
