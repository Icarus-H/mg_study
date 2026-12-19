"""Signed WeCom callbacks and outbox delivery against isolated MySQL and fake HTTP."""

import base64
import hashlib
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters import wecom
from app.adapters.base import DeliveryFailure
from app.api.v1 import wecom as callbacks
from app.clients.notification import notify
from app.core.config import BASE, settings
from app.core.db import transaction
from app.repositories import accounts, integration
from app.services import assistant
from app.services.integration import process_one

API = "/api/junqin/wecom"
CALLBACK = f"{API}/callback"
H5 = "/wechat_app/h5/?view=leave&id=1"


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    aes_key = base64.b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    for name, value in {
        "wecom_enabled": True,
        "wecom_corp_id": uuid4().hex,
        "wecom_agent_id": 1000002,
        "wecom_secret": secrets.token_hex(),
        "wecom_token": secrets.token_hex(12),
        "wecom_encoding_aes_key": aes_key,
        "wecom_api_base": "https://proxy.invalid/qyapi",
        "wecom_proxy_token": secrets.token_hex(),
        "wecom_public_url": "https://demo.invalid/",
        "wecom_card_mode": "compatible",
        "wecom_h5_bridge_enabled": True,
        "wecom_flow_keys": {},
        "wecom_portal_config": "",
        "wecom_portal_overrides_path": str(tmp_path / "overrides.json"),
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(wecom, "_expiry", 0.0)
    monkeypatch.setattr(wecom, "_cached_token", None)


@pytest.fixture
def sent(monkeypatch):
    messages = []
    token = secrets.token_hex()

    def respond(self, request):
        assert request.headers["X-Proxy-Token"] == settings.wecom_proxy_token
        assert request.url.host == "proxy.invalid"
        if request.method == "GET":
            assert request.url.path == "/qyapi/cgi-bin/gettoken"
            assert request.url.params["corpid"] == settings.wecom_corp_id
            assert request.url.params["corpsecret"] == settings.wecom_secret
            return httpx.Response(200, json={"access_token": token, "expires_in": 7200})
        assert request.url.path == "/qyapi/cgi-bin/message/send"
        assert request.url.params["access_token"] == token
        body = json.loads(request.content)
        assert body["agentid"] == settings.wecom_agent_id
        messages.append(body)
        return httpx.Response(200, json={"errcode": 0})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    return messages


def signed(encrypted):
    stamp, nonce = str(int(time.time())), secrets.token_hex(4)
    raw = "".join(sorted([settings.wecom_token, stamp, nonce, encrypted]))
    return {
        "timestamp": stamp,
        "nonce": nonce,
        "msg_signature": hashlib.sha1(raw.encode()).hexdigest(),
    }


def envelope(xml):
    encrypted = wecom.encrypt(xml)
    return {
        "params": signed(encrypted),
        "content": f"<xml><Encrypt><![CDATA[{encrypted}]]></Encrypt></xml>",
    }


def message(sender, text, agent=None):
    return envelope(
        f"<xml><FromUserName>{sender}</FromUserName><MsgType>text</MsgType>"
        f"<Content><![CDATA[{text}]]></Content><MsgId>{secrets.randbits(63)}</MsgId>"
        f"<AgentID>{agent or settings.wecom_agent_id}</AgentID></xml>"
    )


def post(client, payload):
    response = client.post(CALLBACK, **payload)
    assert response.status_code == 200 and response.content == b""
    assert response.headers["content-type"].startswith("text/plain")


def test_cvm_proxy_allowlist():
    script = (BASE / "scripts/setup_cvm_wecom_proxy.sh").read_text(encoding="utf-8")
    site = script.split("<<EOF\n", 1)[1].split("\nEOF", 1)[0].replace("\\$", "$")
    paths = ["/api/junqin/wecom/", "/wechat_app/h5/", "/junqin_web/assets/"]
    assert sorted(re.findall(r"location (.+?) \{", site)) == sorted(
        ["= /proxy-health", "/qyapi/", *paths, "/"]
    )
    assert r'return 200 "ok\n";' in site
    assert 'if ($http_x_proxy_token != "${PROXY_TOKEN}") { return 403; }' in site
    assert "location / { return 404; }" in site
    for path in paths:
        block = site.split(f"location {path} {{", 1)[1].split("\n    }", 1)[0]
        assert "proxy_pass http://127.0.0.1:${TUNNEL_PORT};" in block
        assert "proxy_read_timeout 65s;" in block
        assert "proxy_set_header Host $http_host;" in block
        assert "proxy_set_header X-Real-IP $remote_addr;" in block
        assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" in block
        assert "proxy_set_header X-Forwarded-Proto $scheme;" in block


def test_crypto_and_handshake(client, monkeypatch):
    answer = "企微验证 ✨"
    cipher = wecom.encrypt(answer)
    assert cipher != wecom.encrypt(answer)
    assert len(base64.b64decode(cipher)) % 32 == 0
    assert wecom.decrypt(cipher) == answer
    params = signed(cipher)
    assert wecom.verify_signature(**params, encrypted=cipher)
    params["echostr"] = cipher
    assert client.get(CALLBACK, params=params).text == answer
    assert client.get(CALLBACK, params={**params, "nonce": "!"}).status_code == 403
    broken = cipher[:-4]
    invalid = {**signed(broken), "echostr": broken}
    assert client.get(CALLBACK, params=invalid).status_code == 403
    assert client.get(f"{API}/mode").json()["data"] == {
        "enabled": True,
        "configured": True,
    }
    monkeypatch.setattr(settings, "wecom_corp_id", uuid4().hex)
    with pytest.raises(ValueError):
        wecom.decrypt(cipher)
    assert client.get(CALLBACK, params=params).status_code == 403
    monkeypatch.setattr(settings, "wecom_token", "")
    assert not client.get(f"{API}/mode").json()["data"]["configured"]


def test_callback_rejections_and_events(client, monkeypatch, sent):
    sender = uuid4().hex
    request = message(sender, "切换 管理员")
    bad = message(sender, "成绩")
    bad["params"]["nonce"] = "!"
    dtd = '<!DOCTYPE xml [<!ENTITY name "event">]>'
    for payload in (
        bad,
        message(sender, "成绩", agent=1),
        envelope("<xml>"),
        envelope(dtd + "<xml><MsgType>&name;</MsgType></xml>"),
        {**request, "content": dtd + request["content"]},
    ):
        assert client.post(CALLBACK, **payload).status_code == 403
    post(client, envelope("<xml><MsgType>event</MsgType></xml>"))
    monkeypatch.setattr(settings, "wecom_enabled", False)
    echo = wecom.encrypt("test")
    assert (
        client.get(CALLBACK, params={**signed(echo), "echostr": echo}).status_code
        == 403
    )
    assert client.post(CALLBACK, **request).status_code == 403
    assert not sent


def test_duplicate_expires(monkeypatch):
    message_id = uuid4().hex
    monkeypatch.setattr(callbacks, "monotonic", lambda: 100)
    assert not callbacks._duplicate(message_id)
    assert callbacks._duplicate(message_id)
    monkeypatch.setattr(callbacks, "monotonic", lambda: 401)
    assert not callbacks._duplicate(message_id)


def test_unbound_and_demo_switch(client, sent, monkeypatch):
    sender = uuid4().hex
    monkeypatch.setattr(settings, "demo_enabled", False)
    post(client, message(sender, "切换 管理员"))
    assert sent[-1]["touser"] == sender and "绑定" in sent[-1]["text"]["content"]
    with transaction() as db:
        assert not integration.find_user_by_wecom(db, sender)
    monkeypatch.setattr(settings, "demo_enabled", True)
    for name, role in (
        ("张明宇", "student"),
        ("林班主任", "team_leader"),
        ("张经理", "manager"),
        ("管理员", "admin"),
        ("陈顾问", "employee"),
    ):
        post(client, message(sender, f"切换 {name}"))
        with transaction() as db:
            assert integration.find_user_by_wecom(db, sender)["role_code"] == role
            db.execute("SELECT id FROM sys_user WHERE wecom_userid=%s", (sender,))
            assert len(db.fetchall()) == 1


def test_chat_ack_dedup_and_session_reset(client, sent, monkeypatch):
    sender, conversation = uuid4().hex, str(uuid4())
    calls = []

    def invoke(endpoint, key, params):
        # A remote Dify callback must see the session from another connection.
        with transaction() as db:
            user = accounts.session_user(db, params["inputs"]["session_token"])
        assert user and params["user"] == f"uid_{user['user_id']}"
        calls.append(params)
        return {"answer": f"去办理 {H5}。", "conversation_id": conversation}

    async def observe(scope, receive, send):
        async def on_response(event):
            if event["type"] == "http.response.body":
                assert not calls
            await send(event)

        await client.app(scope, receive, on_response)

    monkeypatch.setattr(assistant, "invoke", invoke)
    post(client, message(sender, "切换 张明宇"))
    query = message(sender, "我要请假")
    post(TestClient(observe), query)
    post(client, query)
    assert len(calls) == 1 and calls[0]["query"] == "我要请假"
    assert sent[-1]["touser"] == sender
    assert sent[-1]["textcard"]["url"] == settings.wecom_public_url.rstrip("/") + H5
    assert sent[-1]["textcard"]["btntxt"] == "查看详情"
    monkeypatch.setattr(settings, "wecom_public_url", "")
    post(client, message(sender, "继续"))
    assert H5 in sent[-1]["text"]["content"]
    assert calls[1]["conversation_id"] == conversation
    token = calls[0]["inputs"]["session_token"]
    assert calls[1]["inputs"]["session_token"] == token
    post(client, message(sender, "切换 林班主任"))
    with transaction() as db:
        assert not accounts.session_user(db, token)
    post(client, message(sender, "切换 张明宇"))
    post(client, message(sender, "继续"))
    assert len(calls) == 3 and "conversation_id" not in calls[2]


def test_token_cache_and_refresh(monkeypatch):
    monkeypatch.setattr(settings, "wecom_proxy_token", "")
    tokens = []

    def fresh(self, request):
        assert "X-Proxy-Token" not in request.headers
        tokens.append(secrets.token_hex())
        return httpx.Response(200, json={"access_token": tokens[-1], "expires_in": 180})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fresh)
    start = time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: wecom.access_token(), range(8)))
    assert len(tokens) == 1 and results == tokens * 8
    assert start + 60 <= wecom._expiry <= time.monotonic() + 60
    monkeypatch.setattr(wecom, "_expiry", time.monotonic() - 1)
    assert wecom.access_token() != tokens[0] and len(tokens) == 2


def test_utf8_chunks(sent):
    content = "办理进度🙂！" * 350
    wecom.send_text(uuid4().hex, content)
    parts = [msg["text"]["content"] for msg in sent]
    assert "".join(parts) == content
    assert all(0 < len(part.encode()) <= 2048 for part in parts)


def test_single_recipient_only(sent):
    for recipient in ("@all", "a|b", ""):
        with pytest.raises(DeliveryFailure):
            wecom.send_text(recipient, "进度")
    assert not sent


def test_rebinding_during_chat(client, sent, monkeypatch):
    sender, other = uuid4().hex, uuid4().hex
    post(client, message(sender, "切换 张明宇"))

    def takeover(db, user, token, body):
        with transaction() as second:
            integration.bind_wecom(second, user["user_id"], other)
        return {"answer": "原账号的消息", "conversation_id": str(uuid4())}

    monkeypatch.setattr(assistant, "chat", takeover)
    post(client, message(sender, "我的成绩"))
    assert "原账号" not in sent[-1]["text"]["content"]
    with transaction() as db:
        uid = integration.find_user_by_wecom(db, other)["user_id"]
        assert not integration.wecom_conversation(
            db, integration.conversation_key(sender, uid)
        )


@pytest.mark.parametrize("target", [H5, None])
def test_notification_outbox(sent, target):
    sender = uuid4().hex
    with transaction() as db:
        uid = accounts.find_account(db, username="teacher_lin")["user_id"]
        integration.bind_wecom(db, uid, sender)
        assert integration.wecom_userid(db, uid) == sender
        nid = notify(db, uid, "申请进度", "已更新", "demo", uid, target_url=target)
        assert not sent
    assert process_one()
    assert len(sent) == 1 and sent[0]["touser"] == sender
    if target:
        assert sent[0]["textcard"]["url"] == settings.wecom_public_url.rstrip("/") + H5
    else:
        assert "已更新" in sent[0]["text"]["content"]
    with transaction() as db:
        db.execute("SELECT status FROM notification_log WHERE id=%s", (nid,))
        assert db.fetchone()["status"] == "sent"


@pytest.mark.parametrize("enabled,bound", [(True, True), (True, False), (False, True)])
def test_remote_notification_channel(monkeypatch, sent, enabled, bound):
    monkeypatch.setattr(settings, "mock_base_services", False)
    monkeypatch.setattr(settings, "wecom_enabled", enabled)
    monkeypatch.setattr(settings, "notification_url", "https://notify.invalid/send")
    receipt = httpx.Response(200, json={"code": 0, "data": {"send_status": "sent"}})
    remote = Mock(return_value=receipt)
    monkeypatch.setattr(httpx, "post", remote)
    with transaction() as db:
        username = "other" if bound else "teacher2"
        uid = accounts.find_account(db, username=username)["user_id"]
        if bound:
            integration.bind_wecom(db, uid, uuid4().hex)
        notify(db, uid, "申请进度", "已更新", "demo", uid)
    assert process_one()
    remote.assert_called_once()
    use_wecom = enabled and bound
    assert remote.call_args.kwargs["json"]["channels"] == [
        "system" if use_wecom else "wechat"
    ]
    assert len(sent) == int(use_wecom)
