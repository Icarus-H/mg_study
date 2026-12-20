"""Official Account test-mode handshake, OAuth and notification transport."""

import hashlib
import hmac
import json
import logging
import secrets
import time
from http.client import HTTPSConnection
from threading import Lock
from urllib.parse import urlencode

import httpx
from pymysql.err import MySQLError

from app.adapters import wecom
from app.adapters.base import BaseConnectorAdapter, DeliveryFailure
from app.core.config import settings
from app.core.db import transaction
from app.repositories.business import LEAVE, SCORE, TICKET
from app.repositories.integration import openid, wecom_userid


def signature_valid(signature, timestamp, nonce):
    if settings.wechat_mode != "WECHAT_SANDBOX" or not settings.wechat_token:
        return False
    message = "".join(sorted([settings.wechat_token, timestamp, nonce]))
    digest = hashlib.sha1(
        message.encode()
    ).hexdigest()  # Required by the WeChat callback protocol.
    return hmac.compare_digest(digest.encode(), signature.encode())


def _request(path, params=None, body=None):
    # WeChat requires credentials in query strings. Keep these URLs out of HTTP client logs.
    conn = HTTPSConnection("api.weixin.qq.com", timeout=5)
    try:
        if params:
            path += "?" + urlencode(params)
        encoded = json.dumps(body, ensure_ascii=False).encode() if body else None
        conn.request(
            "POST" if body else "GET",
            path,
            encoded,
            {"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise DeliveryFailure(f"微信服务返回 HTTP {response.status}")
        data = json.loads(response.read())
        if data.get("errcode"):
            raise DeliveryFailure(f"微信服务错误码 {int(data['errcode'])}")
        return data
    finally:
        conn.close()


def _credentials():
    if not settings.wechat_app_id or not settings.wechat_app_secret:
        raise DeliveryFailure("请配置微信测试号")
    return {"appid": settings.wechat_app_id, "secret": settings.wechat_app_secret}


def authorization(user_id):
    _credentials()
    if not settings.wechat_public_url.startswith("https://"):
        raise DeliveryFailure("请配置 HTTPS 站点域名")
    state = secrets.token_hex(16)
    query = urlencode(
        {
            "appid": settings.wechat_app_id,
            "redirect_uri": settings.wechat_public_url.rstrip("/")
            + "/api/junqin/wechat/oauth/callback",
            "response_type": "code",
            "scope": "snsapi_base",
            "state": state,
        }
    )
    issued = f"{user_id}.{int(time.time())}"
    cookie = f"{issued}.{_mac(issued, state)}"
    return (
        f"https://open.weixin.qq.com/connect/oauth2/authorize?{query}#wechat_redirect",
        cookie,
    )


def _mac(issued, state):
    return hmac.new(
        settings.wechat_app_secret.encode(),
        f"wechat-bind:{issued}:{state}".encode(),
        "sha256",
    ).hexdigest()


def exchange(cookie, state, code):
    credentials = _credentials()
    user, timestamp, mac = cookie.split(".")
    if not hmac.compare_digest(_mac(f"{user}.{timestamp}", state), mac):
        raise DeliveryFailure("微信授权状态无效")
    if not 0 <= time.time() - int(timestamp) <= 300:
        raise DeliveryFailure("微信授权已超时")
    data = _request(
        "/sns/oauth2/access_token",
        {**credentials, "code": code, "grant_type": "authorization_code"},
    )
    if not data.get("openid"):
        raise DeliveryFailure("无法取得微信身份")
    return int(user), data["openid"], data.get("unionid")


_token_lock = Lock()
_cached_token = None
_expiry = 0.0


def _access_token():
    global _cached_token, _expiry
    with _token_lock:
        if time.monotonic() >= _expiry:
            data = _request(
                "/cgi-bin/stable_token",
                body={**_credentials(), "grant_type": "client_credential"},
            )
            _cached_token = data["access_token"]
            _expiry = time.monotonic() + max(0, int(data["expires_in"]) - 120)
        return _cached_token


class WechatMpAdapter(BaseConnectorAdapter):
    def _business_push(self, payload):
        # 站内已受理。企微补充提醒失败不能触发站内重投或重复推送。
        try:
            with transaction() as db:
                userid = wecom_userid(db, payload["user_id"])
            if userid:
                wecom.push(
                    userid,
                    payload["title"],
                    payload["content"],
                    payload.get("target_url"),
                )
        except (
            DeliveryFailure,
            MySQLError,
            httpx.HTTPError,
            httpx.InvalidURL,
            OSError,
            ValueError,
            LookupError,
            TypeError,
        ) as exc:
            logging.getLogger("uvicorn.error").warning(
                "站内通知已受理，企微补充提醒失败 %s #%s (%s)",
                payload["related_type"],
                payload["related_id"],
                type(exc).__name__,
            )

    def deliver(self, key, biz_type, biz_id, payload):
        remote = biz_type == "remote_notify"
        channels = payload.get("channels", [payload.get("channel", "wechat")])
        if remote and channels == ["system"]:
            super().deliver(key, biz_type, biz_id, payload)
            if (
                settings.wecom_enabled
                and settings.wecom_business_push
                and payload.get("related_type") in (LEAVE, TICKET, SCORE)
            ):
                self._business_push(payload)
            return
        if (
            settings.wecom_enabled
            and biz_type != "manual"
            and {"wechat", "wecom"}.intersection(channels)
        ):
            with transaction() as db:
                userid = wecom_userid(db, payload["user_id"])
            if userid:
                if remote:
                    # 通知中心保留站内回执，外部消息只经企微投递一次。
                    super().deliver(
                        key, biz_type, biz_id, {**payload, "channels": ["system"]}
                    )
                return wecom.push(
                    userid,
                    payload["title"],
                    payload["content"],
                    payload.get("target_url"),
                )
        if remote or settings.wechat_mode != "WECHAT_SANDBOX":
            return super().deliver(key, biz_type, biz_id, payload)
        if biz_type == "manual":
            _access_token()  # A health probe never pushes a message to a real recipient.
            return
        with transaction() as db:
            recipient = openid(db, payload["user_id"])
        if not recipient:
            raise DeliveryFailure("收件人尚未绑定微信")
        title, content = payload["title"], payload["content"]
        link = ""
        if settings.wechat_public_url and payload.get("target_url"):
            link = (
                settings.wechat_public_url.rstrip("/")
                + "/"
                + payload["target_url"].lstrip("/")
            )
        if settings.wechat_template_id:
            path = "/cgi-bin/message/template/send"
            body = {
                "touser": recipient,
                "template_id": settings.wechat_template_id,
                "url": link,
                "client_msg_id": hashlib.sha256(key.encode()).hexdigest()[:32],
                "data": {"title": {"value": title}, "content": {"value": content}},
            }
        else:
            path = "/cgi-bin/message/custom/send"
            body = {
                "touser": recipient,
                "msgtype": "text",
                "text": {"content": f"{title}\n{content}\n{link}".strip()},
            }
        _request(path, {"access_token": _access_token()}, body)
