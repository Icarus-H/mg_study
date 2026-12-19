"""EX-02 仅清洗输出，不让已脱敏的值参与业务判断。"""

import re
from datetime import datetime
from decimal import Decimal

SENSITIVE = {
    "password",
    "password_hash",
    "audit_internal_note",
    "session_token",
    "code",
    "wechat_openid",
    "wechat_unionid",
    "wecom_userid",
    "idempotency_key",
    "preview_token",
    "pending_action",
    "lease_token",
    "api_key",
    "authorization",
    "access_token",
    "student_user_id",
    "class_teacher_id",
    "owner_department",
    "dimension_scores",
    "composite_score",
    "match_score",
    "negative_tags",
    "weights",
}
STATUSES = {
    "pending",
    "approved",
    "rejected",
    "returned",
    "cancelled",
    "processing",
    "resolved",
    "closed",
    "done",
    "in_progress",
    "sent",
    "failed",
    "retrying",
    "success",
    "active",
    "graduated",
    "suspended",
    "withdrawn",
    "normal",
    "disabled",
}
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?(1[3-9]\d)[- ]?\d{4}[- ]?(\d{4})(?!\d)")


def clean(value, key=""):
    if isinstance(value, dict):
        return {
            k: clean(v, k.lower())
            for k, v in value.items()
            if k.lower() not in SENSITIVE
        }
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if value is None:
        return None
    if key in {"phone", "contact_info", "email"}:
        value = str(value)
        if not (PHONE.search(value) or EMAIL.search(value)):
            return "***"
    if key == "status" and value not in STATUSES:
        return None
    if key == "leave_type" and value not in {"personal", "sick", "emergency"}:
        return None
    if key in {"score", "satisfaction"}:
        low, high = (0, 100) if key == "score" else (1, 5)
        try:
            return float(value) if low <= float(value) <= high else None
        except (ValueError, TypeError):
            return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, str):
        if key.endswith(("_time", "_at", "_date")):
            try:
                datetime.fromisoformat(value)
            except ValueError:
                return None
        if key == "attachment_url" and not value.startswith(("https://", "http://")):
            return None
        return EMAIL.sub("***@***", PHONE.sub(r"\1****\2", value.strip()))
    return value
