"""通用工具：时间、脱敏、JSON 序列化。"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal

CN_TZ_OFFSET = timedelta(hours=8)


def now() -> datetime:
    """本地时间（容器/主机为本地时区时直接使用；本项目运行环境为 Asia/Shanghai）。"""
    return datetime.now()


def today() -> date:
    return now().date()


def to_iso(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def mask_phone(value: str | None) -> str | None:
    if not value:
        return value
    digits = str(value)
    # 找回手机号/长数字串
    if re.fullmatch(r"1\d{10}", digits):
        return digits[:3] + "****" + digits[-4:]
    # 邮箱
    if "@" in digits:
        name, domain = digits.split("@", 1)
        if len(name) <= 1:
            return "*@" + domain
        if len(name) == 2:
            return name[0] + "*@" + domain
        return name[0] + "***" + name[-1] + "@" + domain
    # 其它联系方式：保留前 2 后 2
    if len(digits) >= 7:
        return digits[:2] + "****" + digits[-2:]
    return "****"


def mask_contact(value: str | None) -> str | None:
    """手机号/邮箱脱敏统一入口。"""
    if not value:
        return value
    text = str(value)
    if "@" in text:
        return mask_phone(text)
    # 一段文本里可能夹杂手机号，做局部替换
    masked = re.sub(r"1\d{10}", lambda m: m.group(0)[:3] + "****" + m.group(0)[-4:], text)
    if masked != text:
        return masked
    return mask_phone(text)


def json_loads(value, default=None):
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def json_dumps(value) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


def days_left(deadline: datetime | None) -> int | None:
    if not deadline:
        return None
    return (deadline.date() - today()).days


def model_to_dict(obj, fields: list[str]) -> dict:
    data = {}
    for field in fields:
        value = getattr(obj, field, None)
        data[field] = to_iso(value)
    return data
