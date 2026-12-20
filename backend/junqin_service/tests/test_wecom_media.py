"""企微加密回调与 H5 共用私有材料，出站使用 HTTP 替身。"""

import base64
import json
import secrets
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
import test_wecom
from fastapi import HTTPException
from test_wecom import API, envelope, post

from app.adapters import wecom
from app.adapters.base import DeliveryFailure
from app.core.config import settings
from app.core.db import transaction
from app.repositories import accounts, integration
from app.services import wecom_media as media
from app.services import wecom_portal as portal
from app.services.auth import ACCOUNTS

MEDIA = f"{API}/media"
configured = test_wecom.configured


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "wecom_media_dir", str(tmp_path / "files"))
    monkeypatch.setattr(settings, "wecom_max_upload_mb", 1)
    monkeypatch.setattr(settings, "dify_base_url", "https://dify.invalid")


def bind(role):
    sender = uuid4().hex
    with transaction() as db:
        uid = accounts.find_account(db, username=ACCOUNTS[role])["user_id"]
        assert integration.bind_wecom(db, uid, sender)
    return sender, uid


def callback(sender, kind, extra=""):
    return envelope(
        f"<xml><FromUserName>{sender}</FromUserName><MsgType>{kind}</MsgType>"
        f"<MsgId>{uuid4().hex}</MsgId><AgentID>{settings.wecom_agent_id}</AgentID>"
        f"<MediaId>media-123</MediaId>{extra}</xml>"
    )


@pytest.fixture
def transport(monkeypatch):
    sent = []
    token = secrets.token_hex()
    download = Mock(return_value=httpx.Response(200, content=b"example"))

    def respond(self, request):
        assert request.headers["X-Proxy-Token"] == settings.wecom_proxy_token
        assert request.url.params["access_token"] == token
        if request.method == "GET":
            assert request.url.path == "/qyapi/cgi-bin/media/get"
            assert request.url.params["media_id"] == "media-123"
            return download()
        assert request.url.path == "/qyapi/cgi-bin/message/send"
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"errcode": 0})

    monkeypatch.setattr(wecom, "access_token", lambda: token)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    return download, sent


@pytest.mark.parametrize(
    "kind,extra,remote,filename,mime",
    [
        ("image", "", "", "image.jpg", "image/jpeg"),
        ("voice", "<Format>amr</Format>", "", "voice.amr", "audio/amr"),
        (
            "file",
            "<Title>附件.pdf</Title>",
            "proof.pdf",
            "proof.pdf",
            "application/pdf",
        ),
        ("file", "<FileName>补充.txt</FileName>", "", "补充.txt", "text/plain"),
    ],
)
def test_callback_material(
    client, transport, monkeypatch, kind, extra, remote, filename, mime
):
    sender, uid = bind("student")
    download, sent = transport
    blob = secrets.token_bytes(32)
    download.return_value = httpx.Response(
        200,
        content=blob,
        headers={
            "Content-Type": "application/octet-stream",
            "Content-Disposition": f'attachment; filename="{remote}"',
        },
    )
    key = secrets.token_hex()
    monkeypatch.setattr(settings, "dify_chat_api_key", key)
    url = "https://dify.invalid/v1/files/upload"
    upload = Mock(
        return_value=httpx.Response(
            201, request=httpx.Request("POST", url), json={"id": "dify-123"}
        )
    )
    monkeypatch.setattr(httpx, "post", upload)
    payload = callback(sender, kind, extra)
    post(client, payload)
    post(client, payload)
    download.assert_called_once()
    upload.assert_called_once_with(
        url,
        headers={"Authorization": f"Bearer {key}"},
        data={"user": f"uid_{uid}"},
        files={"file": (filename, blob, mime)},
        timeout=settings.dify_timeout,
        trust_env=False,
    )
    (item,) = media.list_for_user(uid)
    assert item["source"] == "wecom" and item["purpose"] == kind
    assert item["filename"] == filename and item["dify_file_id"] == "dify-123"
    assert media.get_file(item["file_id"])[1].read_bytes() == blob
    assert all(message["touser"] == sender for message in sent)
    urls = [
        urlsplit(message["textcard"]["url"])
        for message in sent
        if "textcard" in message
    ]
    queries = [parse_qs(url.query) for url in urls]
    assert {url.fragment for url in urls} == {"student/leave", "student/feedback"}
    for url, query in zip(urls, queries):
        assert url.path == "/portal/" and query["wecom_ticket"]
        assert query["attach"] == [media.download_url(item["file_id"])]
        assert client.get(query["attach"][0]).content == blob


@pytest.mark.parametrize(
    "role,kind,hook", [("employee", "voice", "M3"), ("manager", "file", "M1")]
)
def test_hooks_without_public_url(client, transport, monkeypatch, role, kind, hook):
    sender, uid = bind(role)
    _, sent = transport
    monkeypatch.setattr(settings, "wecom_public_url", "")
    upload = Mock(side_effect=AssertionError("未配置 Dify 时不应调用"))
    monkeypatch.setattr(httpx, "post", upload)
    post(client, callback(sender, kind, "<Title>proof.pdf</Title>"))
    (item,) = media.list_for_user(uid)
    assert item["dify_file_id"] is None
    text = "".join(message["text"]["content"] for message in sent)
    assert hook in text and "sig=" not in text and "ticket=" not in text
    if role == "employee":
        assert "M1" not in text


def test_unbound_and_invalid_media(client, transport):
    download, sent = transport
    post(client, callback(uuid4().hex, "image"))
    assert "绑定" in sent[-1]["text"]["content"]
    download.assert_not_called()
    sender, uid = bind("student")
    sent.clear()
    post(client, callback(sender, "file", "<Title>bad.exe</Title>"))
    download.return_value = httpx.Response(200, content=bytes(1024 * 1024 + 1))
    post(client, callback(sender, "image"))
    assert len(sent) == 2 and all("text" in message for message in sent)
    assert media.list_for_user(uid) == []


def test_media_uses_routed_app_only_when_enabled(
    client, transport, tmp_path, monkeypatch
):
    sender, uid = bind("manager")
    flow = "m1_customer_eval"
    config = portal.get_portal()
    config["routing"]["by_wecom_userid"][sender] = flow
    path = tmp_path / "portal.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(settings, "wecom_portal_config", str(path))
    monkeypatch.setattr(settings, "dify_chat_api_key", secrets.token_hex())
    key = secrets.token_hex()
    monkeypatch.setattr(settings, "wecom_flow_keys", {flow: key})
    upload = Mock(return_value="uploaded")
    monkeypatch.setattr(media.dify, "upload_file", upload)
    post(client, callback(sender, "image"))
    upload.assert_not_called()
    config["flows"][flow]["enabled"] = True
    path.write_text(json.dumps(config), encoding="utf-8")
    post(client, callback(sender, "image"))
    upload.assert_called_once_with(key, uid, "image.jpg", b"example", "image/jpeg")
    assert media.list_for_user(uid)[0]["dify_file_id"] == "uploaded"


def test_rebind_while_downloading(client, transport):
    sender, uid = bind("student")
    download, sent = transport

    def replace_sender():
        with transaction() as db:
            assert integration.bind_wecom(db, uid, uuid4().hex)
        return httpx.Response(200, content=b"private")

    download.side_effect = replace_sender
    post(client, callback(sender, "image"))
    assert media.list_for_user(uid) == []
    assert len(sent) == 1 and "变更" in sent[0]["text"]["content"]


def test_download_error_is_not_a_file(transport):
    download, _ = transport
    download.return_value = httpx.Response(
        200, json={"errcode": 40007, "errmsg": "invalid media"}
    )
    with pytest.raises(DeliveryFailure, match="40007"):
        wecom.download_media("media-123", 1024)
    download.return_value = httpx.Response(200, content=iter([b"ab", b"cd"]))
    with pytest.raises(DeliveryFailure, match="大小限制"):
        wecom.download_media("media-123", 3)
    assert download.return_value.is_closed


def test_dify_failure_keeps_local_file(monkeypatch):
    monkeypatch.setattr(httpx, "post", Mock(side_effect=httpx.ReadTimeout("timeout")))
    item = media.save_bytes(
        "proof-user@example.invalid.pdf",
        b"proof",
        "application/pdf",
        1,
        "wecom",
        purpose="联系 user@example.invalid",
        dify_key=secrets.token_hex(),
    )
    assert item["dify_file_id"] is None
    assert item["filename"] == "***@***.pdf" and item["purpose"] == "联系 ***@***"
    assert media.list_for_user(1) == [item]
    assert media.get_file(item["file_id"])[1].read_bytes() == b"proof"


def test_h5_private_files(client, headers, tmp_path):
    owner, other = headers("student"), headers("other")
    blob = "报名材料".encode()
    payload = {
        "filename": r"..\..\folder/../申请.txt",
        "content_type": "text/html",
        "data_base64": base64.b64encode(blob).decode(),
        "purpose": "补充材料",
    }
    assert client.post(f"{MEDIA}/upload", json=payload).status_code == 401
    item = client.post(f"{MEDIA}/upload", json=payload, headers=owner).json()["data"]
    assert item["filename"] == "申请.txt" and item["content_type"] == "text/plain"
    assert item["size"] == len(blob) and item["purpose"] == "补充材料"
    assert item["source"] == "h5"
    path = media.get_file(item["file_id"])[1]
    assert path == tmp_path / "files" / (item["file_id"] + ".txt")
    assert path.read_bytes() == blob
    with pytest.raises(HTTPException) as exc:
        media.get_file("../index.json")
    assert exc.value.status_code == 404
    assert client.get(MEDIA, headers=owner).json()["data"] == [item]
    assert client.get(MEDIA, headers=other).json()["data"] == []
    url = item["download_url"]
    unsigned = urlsplit(url).path
    assert client.get(unsigned).status_code == 403
    assert client.get(unsigned, headers=other).status_code == 403
    assert client.get(unsigned, headers=headers("admin")).content == blob
    assert client.get(unsigned, headers=owner).content == blob
    assert client.get(url + "0").status_code == 403
    assert client.get(url + "0", headers=owner).status_code == 403
    assert client.get(url.replace(item["file_id"], uuid4().hex)).status_code == 403
    download = client.get(url)
    assert download.content == blob
    assert download.headers["content-disposition"].startswith("attachment")
    assert download.headers["x-content-type-options"] == "nosniff"


def test_h5_invalid_media(client, headers):
    owner = headers("student")
    payload = {
        "filename": "proof.pdf",
        "content_type": "application/pdf",
        "data_base64": "YQ==",
    }
    for invalid, status in (
        ({"filename": "../index.html"}, 422),
        ({"data_base64": "!"}, 422),
        ({"data_base64": base64.b64encode(bytes(1024 * 1024 + 1)).decode()}, 413),
        ({"data_base64": base64.b64encode(bytes(1024 * 1024 + 3)).decode()}, 413),
    ):
        result = client.post(
            f"{MEDIA}/upload", headers=owner, json={**payload, **invalid}
        )
        assert result.status_code == status and result.json()["code"] == 4001
    assert client.get(MEDIA, headers=owner).json()["data"] == []
