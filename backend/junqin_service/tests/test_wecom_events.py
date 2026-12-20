"""企微菜单、身份切换与短时 H5 链接。沿用加密回调和独立测试库。"""

import json
import secrets
from copy import deepcopy
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
import test_wecom
from test_wecom import API, envelope, message, post

from app.adapters import wecom
from app.adapters.base import DeliveryFailure
from app.clients import dify
from app.core.config import BASE, settings
from app.core.db import transaction
from app.repositories import accounts, integration
from app.services import assistant, auth
from app.services import wecom as bridge

EXCHANGE = f"{API}/h5-bridge/exchange"
PORTAL = json.loads((BASE / "config/wecom_portal.json").read_text(encoding="utf-8"))
configured = test_wecom.configured


@pytest.fixture
def outbox(monkeypatch):
    messages = []
    monkeypatch.setattr(
        wecom, "_send", lambda who, kind, item: messages.append({"to": who, kind: item})
    )
    return messages


def bind(sender, role="student"):
    with transaction() as db:
        user = accounts.find_account(db, username=auth.ACCOUNTS[role])
        assert integration.bind_wecom(db, user["user_id"], sender)
        return user


def event(sender, key):
    name = "click" if key else "enter_agent"
    return envelope(
        f"<xml><FromUserName>{sender}</FromUserName><MsgType>event</MsgType>"
        f"<Event>{name}</Event><EventKey>{key}</EventKey><CreateTime>123</CreateTime>"
        f"<AgentID>{settings.wecom_agent_id}</AgentID></xml>"
    )


def card_params(item):
    url = urlsplit(item["textcard"]["url"])
    assert url.netloc == "demo.invalid"
    assert url.path == (
        "/portal/" if url.fragment.startswith("student/") else "/workbench/"
    )
    return {"fragment": url.fragment, **parse_qs(url.query)}


@pytest.mark.parametrize("role", ["prospect", *auth.ACCOUNTS])
def test_all_menu_events_by_role(client, monkeypatch, outbox, role):
    sender = uuid4().hex
    monkeypatch.setattr(settings, "demo_enabled", False)
    user = bind(sender, role) if role != "prospect" else None
    texts, cards = {}, {}
    keys = [
        "home",
        "progress",
        "presets",
        "modules",
        "apply",
        "upload",
        "h5",
        "profile",
        "bind",
        "help",
    ]
    for key in ["", *keys]:
        request = event(sender, f"jq_menu_{key}" if key else "")
        post(client, request)
        assert outbox and all(item["to"] == sender for item in outbox)
        if not key:
            count = len(outbox)
            post(client, request)
            assert len(outbox) == count
        texts[key] = "\n".join(
            item["text"]["content"] for item in outbox if "text" in item
        )
        cards[key] = [card_params(item) for item in outbox if "textcard" in item]
        outbox.clear()

    assert texts[""] == texts["home"]
    assert "绑定" in texts["bind"] and "张明宇" not in texts["bind"]
    prompts = [item["label"] for item in PORTAL["presets"][role]]
    assert texts["presets"].splitlines()[1:] == [
        f"{index}. {label}" for index, label in enumerate(prompts, 1)
    ]
    assert texts["presets"] in texts["home"]
    for flow in PORTAL["flows"].values():
        assert (flow["name"] in texts["modules"]) == (role in flow["allowed_roles"])
    for key in ["home", "profile", "help"]:
        assert ("申请请假" in texts[key]) == (role == "student")
        assert ("请假审批" in texts[key]) == (role in {"team_leader", "admin"})
        assert ("集成管理" in texts[key]) == (role == "admin")
    if not user:
        assert not any(cards.values())
        for key in ["apply", "progress", "upload", "h5", "profile"]:
            assert "绑定" in texts[key]
        return
    if user["phone"]:
        assert user["phone"] not in str(texts)
    assert ("请假" in texts["progress"]) == (role != "employee")
    assert "工单" in texts["progress"]
    assert ("未完成" in texts["progress"]) == (role != "student")
    student = role == "student"
    expected = {"student/leave", "student/feedback"} if student else {"manage/feedback"}
    assert {card["fragment"] for card in cards["apply"]} == expected
    assert cards["upload"][0]["fragment"] == (
        "student/feedback" if student else "manage/feedback"
    )
    assert cards["h5"][0]["fragment"] == ("student/overview" if student else "today")
    tickets = [card["wecom_ticket"][0] for group in cards.values() for card in group]
    assert len(set(tickets)) == len(tickets)


def test_sms_binding_is_sender_scoped_and_consumed(client, outbox, monkeypatch):
    sender = uuid4().hex
    with transaction() as db:
        phone = accounts.find_account(db, username=auth.ACCOUNTS["student"])["phone"]
    code = settings.sms_test_code
    wrong = str((int(code) + 1) % 1000000).zfill(6)

    def send(text, who=sender):
        post(client, message(who, text))
        return outbox[-1]["text"]["content"]

    prompt = send(f"绑定 {phone}")
    assert "验证" in prompt and "****" in prompt and phone not in prompt
    assert "失效" in send(f"验证 {code}", uuid4().hex)
    assert "验证码错误" in send(f"验证 {wrong}")
    with transaction() as db:
        assert not integration.find_user_by_wecom(db, sender)
    assert "绑定成功" in send(f"验证 {code}")
    assert "失效" in send(f"验证 {code}")
    with transaction() as db:
        assert integration.find_user_by_wecom(db, sender)["role_code"] == "student"
        assert not accounts.consume_code(db, phone, code)
    monkeypatch.setattr(settings, "demo_enabled", False)
    assert "联系管理员" in send(f"绑定 {phone}")


def test_h5_card_exchange_and_rebinding(client, outbox, monkeypatch):
    sender = uuid4().hex
    user = bind(sender)
    post(client, event(sender, "jq_menu_upload"))
    ticket = card_params(outbox[-1])["wecom_ticket"][0]
    result = client.post(EXCHANGE, json={"ticket": ticket}).json()["data"]
    assert (
        result["identity"]["user_id"] == user["user_id"] and result["view"] == "upload"
    )
    headers = {"X-Session-Token": result["session_token"]}
    assert (
        client.get(f"{API}/portal", headers=headers).json()["data"]["role_code"]
        == "student"
    )

    def rejected(value):
        response = client.post(EXCHANGE, json={"ticket": value})
        assert response.status_code == 403 and response.json()["code"] == 4003

    for _ in range(2):
        rejected(ticket)
    expired = bridge.create_h5_ticket(user["user_id"], sender, "inbox")
    now = bridge.monotonic()
    monkeypatch.setattr(bridge, "monotonic", lambda: now + 121)
    rejected(expired)
    pending = bridge.create_h5_ticket(user["user_id"], sender, "inbox")
    bind(uuid4().hex)
    rejected(pending)
    assert client.get(f"{API}/portal", headers=headers).status_code == 401


def test_h5_gates(client, outbox, monkeypatch):
    sender = uuid4().hex
    uid = bind(sender)["user_id"]
    ticket = bridge.create_h5_ticket(uid, sender, "inbox")
    monkeypatch.setattr(settings, "wecom_h5_bridge_enabled", False)
    post(client, event(sender, "jq_menu_h5"))
    assert card_params(outbox[-1]) == {"fragment": "student/overview"}
    assert client.post(EXCHANGE, json={"ticket": ticket}).status_code == 403
    monkeypatch.setattr(settings, "wecom_h5_bridge_enabled", True)
    monkeypatch.setattr(settings, "wecom_public_url", "")
    post(client, event(sender, "jq_menu_upload"))
    assert "ticket=" not in outbox[-1]["text"]["content"]


def test_rich_card_falls_back_to_same_link(client, outbox, monkeypatch):
    sender = uuid4().hex
    bind(sender)
    monkeypatch.setattr(settings, "wecom_card_mode", "rich")
    rich = Mock(side_effect=DeliveryFailure("不支持模板卡片"))
    monkeypatch.setattr(wecom, "send_template_card", rich)
    post(client, event(sender, "jq_menu_h5"))
    rich.assert_called_once()
    assert rich.call_args.args[1]["card_action"]["url"] == outbox[-1]["textcard"]["url"]
    assert card_params(outbox[-1])["wecom_ticket"]


def test_numeric_presets_main_extra_app_and_placeholder(
    client, outbox, monkeypatch, tmp_path
):
    sender = uuid4().hex
    uid = bind(sender)["user_id"]
    main = Mock(
        return_value={"answer": "<think>/wechat_app/h5/?view=leave</think>已查询"}
    )
    extra = Mock(return_value={"answer": "<THINK>草稿\n内容</think>另一个应用"})
    monkeypatch.setattr(assistant, "chat", main)
    monkeypatch.setattr(dify, "invoke", extra)
    post(client, message(sender, "0"))
    assert "快捷提问" in outbox[-1]["text"]["content"]
    main.assert_not_called()
    post(client, message(sender, "1"))
    main.assert_called_once()
    assert main.call_args.args[-1].query == "我的请假"
    assert outbox[-1]["text"]["content"] == "已查询"
    module = "m4_student_care"
    post(client, message(sender, "4"))
    assert PORTAL["flows"][module]["placeholder_reply"] in outbox[-1]["text"]["content"]
    extra.assert_not_called()
    config = deepcopy(PORTAL)
    config["flows"][module]["enabled"] = True
    path = tmp_path / "portal.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(settings, "wecom_portal_config", str(path))
    key = secrets.token_hex()
    monkeypatch.setattr(settings, "wecom_flow_keys", {module: key})
    post(client, message(sender, "4"))
    extra.assert_called_once()
    endpoint, app_key, params = extra.call_args.args
    assert endpoint == "chat-messages" and app_key == key
    assert params["query"] == PORTAL["presets"]["student"][3]["query"]
    assert params["inputs"]["flow_id"] == module and params["user"] == f"uid_{uid}"
    with transaction() as db:
        assert (
            accounts.session_user(db, params["inputs"]["session_token"])["user_id"]
            == uid
        )
    assert outbox[-1]["text"]["content"] == "另一个应用"


def test_extra_workflow(monkeypatch):
    module = "m1_customer_eval"
    flow = {
        **PORTAL["flows"][module],
        "flow_id": module,
        "enabled": True,
        "kind": "dify_workflow",
        "input_field": "content",
    }
    key = secrets.token_hex()
    monkeypatch.setattr(settings, "wecom_flow_keys", {module: key})
    workflow = Mock(
        return_value={"text": "次选", "answer": "<think>草稿</think> a@example.com "}
    )
    monkeypatch.setattr(dify, "workflow", workflow)
    assert bridge._extra_chat(flow, " 13812340001 ", 42, "token") == "***@***"
    workflow.assert_called_once_with(key, 42, {"content": "138****0001"})

    del flow["input_field"]
    workflow.return_value = {
        "answer": "<think>仅草稿</think>",
        "summary": "13812340001" + "好" * 1200,
    }
    reply = bridge._extra_chat(flow, "研判", 42, "token")
    workflow.assert_called_with(key, 42, {"text": "研判"})
    assert reply.startswith("138****0001") and len(reply) == 1200

    workflow.return_value = {
        "result": {"建议": "<think>草稿</think>联系 a@example.com", "weights": [1]}
    }
    assert json.loads(bridge._extra_chat(flow, "研判", 42, "")) == {
        "result": {"建议": "联系 ***@***"}
    }
    workflow.return_value = {}
    assert (
        bridge._extra_chat(flow, "研判", 42, "")
        == "M1 客户研判暂时无法响应，请稍后重试。"
    )


def test_overrides_renumber_only_enabled_presets(client, headers, outbox, monkeypatch):
    sender = uuid4().hex
    bind(sender)
    items = [
        {"label": "不展示", "query": "我的工单", "enabled": False},
        {"label": "查分", "query": "我的成绩"},
    ]
    response = client.put(
        f"{API}/presets/student", headers=headers("manager"), json=items
    )
    assert response.status_code == 200
    post(client, event(sender, "jq_menu_presets"))
    assert outbox[-1]["text"]["content"].splitlines()[1:] == ["1. 查分"]
    main = Mock(return_value={"answer": "已查询"})
    monkeypatch.setattr(assistant, "chat", main)
    post(client, message(sender, "2"))
    main.assert_not_called()
    post(client, message(sender, "1"))
    assert main.call_args.args[-1].query == "我的成绩"
