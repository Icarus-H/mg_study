"""轻量级鉴权：HMAC-SHA256 签名的 JWT 风格 token（不引入额外依赖）。

生产环境由网关/统一认证签发 token；本地演示可通过 /api/qimei/auth/dev-login
按用户名换取 token（仅当 QIMEI_DEV_LOGIN=true）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from config import settings
from exceptions import ApiError


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(signing_input: str) -> str:
    digest = hmac.new(
        settings.jwt_secret.encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return _b64url_encode(digest)


def create_token(user_id: int, ttl_minutes: int | None = None) -> str:
    now = int(time.time())
    ttl = (ttl_minutes or settings.jwt_exp_minutes) * 60
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": str(user_id), "iat": now, "exp": now + ttl}
    head = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{head}.{body}"
    return f"{signing_input}.{_sign(signing_input)}"


def decode_token(token: str) -> dict[str, Any]:
    try:
        head, body, signature = token.split(".")
        expected = _sign(f"{head}.{body}")
        if not hmac.compare_digest(expected, signature):
            raise ValueError("bad signature")
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("token expired")
        return payload
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ApiError("登录凭证无效或已过期，请重新登录", code=4001, http_status=401) from exc
