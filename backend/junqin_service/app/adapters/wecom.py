"""WeCom self-built app callback cryptography and outbound messages."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from email.message import Message
from threading import Lock

import httpx
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.adapters.base import DeliveryFailure
from app.core.config import settings


def _cipher():
    encoded = settings.wecom_encoding_aes_key
    if len(encoded) != 43 or not settings.wecom_corp_id:
        raise ValueError("请配置企微 EncodingAESKey 和 CorpID")
    key = base64.b64decode(encoded + "=", validate=True)
    return Cipher(algorithms.AES256(key), modes.CBC(key[:16]))


def configured() -> bool:
    try:
        _cipher()
    except ValueError:
        return False
    return bool(
        settings.wecom_agent_id > 0
        and settings.wecom_secret
        and settings.wecom_token
        and settings.wecom_api_base
    )


def verify_signature(msg_signature, timestamp, nonce, encrypted) -> bool:
    parts = [settings.wecom_token, timestamp, nonce, encrypted]
    if not all(parts) or not msg_signature:
        return False
    digest = hashlib.sha1("".join(sorted(parts)).encode()).hexdigest()
    return hmac.compare_digest(digest.encode(), msg_signature.encode())


def encrypt(plaintext: str) -> str:
    message = plaintext.encode()
    frame = (
        secrets.token_bytes(16)
        + len(message).to_bytes(4, "big")
        + message
        + settings.wecom_corp_id.encode()
    )
    padder = padding.PKCS7(256).padder()  # WeCom pads to 32 bytes.
    encryptor = _cipher().encryptor()
    ciphertext = encryptor.update(padder.update(frame) + padder.finalize())
    return base64.b64encode(ciphertext + encryptor.finalize()).decode()


def decrypt(encrypted: str) -> str:
    decryptor = _cipher().decryptor()
    padded = decryptor.update(base64.b64decode(encrypted, validate=True))
    unpadder = padding.PKCS7(256).unpadder()
    frame = unpadder.update(padded + decryptor.finalize()) + unpadder.finalize()
    end = 20 + int.from_bytes(frame[16:20], "big")
    if frame[end:] != settings.wecom_corp_id.encode():
        raise ValueError("企微消息长度或接收企业不匹配")
    return frame[20:end].decode()


def _download(path, params, body=None, max_bytes=None):
    headers = {}
    if settings.wecom_proxy_token:
        headers["X-Proxy-Token"] = settings.wecom_proxy_token
    request = httpx.Request(
        "GET" if body is None else "POST",
        settings.wecom_api_base.rstrip("/") + path,
        params=params,
        headers=headers,
        json=body,
        extensions={"timeout": httpx.Timeout(5).as_dict()},
    )
    # Client logs full query strings at INFO, including corpsecret/access_token.
    with httpx.HTTPTransport(trust_env=False) as transport:
        response = transport.handle_request(request)
        try:
            if response.status_code != 200:
                raise DeliveryFailure(f"企微服务返回 HTTP {response.status_code}")
            content = bytearray()
            for chunk in response.iter_bytes():
                if max_bytes is not None and len(content) + len(chunk) > max_bytes:
                    raise DeliveryFailure("企微文件超过大小限制")
                content.extend(chunk)
            return response.headers, bytes(content)
        finally:
            response.close()


def _parse_json(content):
    try:
        data = json.loads(content)
    except ValueError:
        raise DeliveryFailure("企微服务响应格式错误") from None
    if not isinstance(data, dict):
        raise DeliveryFailure("企微服务响应格式错误")
    if data.get("errcode"):
        raise DeliveryFailure(f"企微服务错误码 {int(data['errcode'])}")
    if data.get("invaliduser") or data.get("unlicenseduser"):
        raise DeliveryFailure("企微收件人不可用")
    return data


def _request(path, params, body=None):
    _, content = _download(path, params, body)
    return _parse_json(content)


_token_lock = Lock()
_cached_token = None
_expiry = 0.0


def access_token() -> str:
    global _cached_token, _expiry
    with _token_lock:
        now = time.monotonic()
        if now >= _expiry:
            if not settings.wecom_corp_id or not settings.wecom_secret:
                raise DeliveryFailure("请配置企微 CorpID 和应用 Secret")
            data = _request(
                "/cgi-bin/gettoken",
                {"corpid": settings.wecom_corp_id, "corpsecret": settings.wecom_secret},
            )
            _cached_token = data["access_token"]
            _expiry = now + max(0, int(data["expires_in"]) - 120)
        return _cached_token


def download_media(media_id, max_bytes):
    headers, content = _download(
        "/cgi-bin/media/get",
        {"access_token": access_token(), "media_id": media_id},
        max_bytes=max_bytes,
    )
    content_type = headers.get("content-type", "application/octet-stream").split(";")[0]
    if "json" in content_type.lower() or content.lstrip().startswith(b'{"errcode"'):
        _parse_json(content)
        raise DeliveryFailure("企微未返回有效文件")
    message = Message()
    message["Content-Disposition"] = headers.get("content-disposition", "")
    return message.get_filename("") or "", content, content_type


def sync_menu(menu_payload):
    try:
        return _request(
            "/cgi-bin/menu/create",
            {"access_token": access_token(), "agentid": settings.wecom_agent_id},
            {"button": menu_payload["button"]},
        )
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError):
        raise DeliveryFailure("企微菜单同步失败，请检查连接配置") from None


def _send(userid, kind, message):
    if not userid or userid.strip().lower() in ("", "@all") or "|" in userid:
        raise DeliveryFailure("企微消息只能发送给单个成员")
    _request(
        "/cgi-bin/message/send",
        {"access_token": access_token()},
        {
            "touser": userid,
            "agentid": settings.wecom_agent_id,
            "msgtype": kind,
            kind: message,
        },
    )


def send_text(userid, content):
    raw = content.encode()
    offset = 0
    while offset < len(raw):
        chunk = raw[offset : offset + 2048].decode(errors="ignore")
        _send(userid, "text", {"content": chunk})
        offset += len(chunk.encode())


def send_textcard(userid, title, description, url, btntxt="查看详情"):
    _send(
        userid,
        "textcard",
        {"title": title, "description": description, "url": url, "btntxt": btntxt},
    )


def send_template_card(userid, card):
    _send(userid, "template_card", card)


def push(userid, title, content, target_url=None):
    if settings.wecom_public_url and target_url:
        url = settings.wecom_public_url.rstrip("/") + "/" + target_url.lstrip("/")
        if len(content.encode()) > 512:
            send_text(userid, content)
            content = "点击查看详情"
        send_textcard(userid, title, content or title, url)
    else:
        send_text(userid, f"{title}\n{content}".strip())
