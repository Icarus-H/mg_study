import secrets
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select

from wenhao_service.models import Log, Setting, Todo, now
from wenhao_service.quality_codex.app import create_app
from wenhao_service.quality_codex.models import (
    Annotation,
    Case,
    Chat,
    Evidence,
    Message,
)
from wenhao_service.quality_codex.schemas import Settings
from wenhao_service.quality_codex.service import maintain
from wenhao_service.schemas.contracts import Rule, Run
from wenhao_service.services.reminders import scan
from wenhao_service.store import Store

P = "/api/wenhao/"
CHAT = P + "chat-sessions"
Q = P + "quality/sessions"
CFG = P + "quality/settings"
ADMIN = {"X-Session-Token": "mock_admin"}
EMP = {"X-Session-Token": "mock_employee"}
STUDENT = {"X-Session-Token": "mock_student"}
GUEST = {"X-Visitor-Token": secrets.token_hex()}
SERVICE = {"X-Service-Key": secrets.token_hex()}
KEY = "?confirm=true"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_BASE_SERVICES", "true")
    monkeypatch.setenv("WENHAO_CHAT_KEY", SERVICE["X-Service-Key"])
    monkeypatch.delenv("WENHAO_AGENT_URL", raising=False)
    store = Store("sqlite:///" + (tmp_path / "test.db").as_posix())
    store.install()
    with TestClient(create_app(store, schedule=False)) as client:
        assert not client.get(Q, headers=ADMIN).json()["data"]["configured"]
        assert client.put(CFG, json={"reviewer": 1}, headers=ADMIN).json()["data"][
            "preview"
        ]
        assert (
            client.post(CHAT, json={"channel": "pc"}, headers=GUEST).status_code == 503
        )
        assert (
            client.put(
                CFG + KEY, json={"reviewer": 1, "at": "00:00"}, headers=ADMIN
            ).status_code
            == 200
        )
        yield client, store


def start(c, h=GUEST):
    return c.post(
        CHAT, json={"channel": "pc", "name": "13812345678"}, headers=h
    ).json()["data"]["id"]


def send(c, sid, text="英国学费", h=GUEST):
    return c.post(
        f"{CHAT}/{sid}/messages",
        json={"content": text, "event_id": "question"},
        headers=h,
    )


def test_access_mask_and_idempotency(env):
    c, _ = env
    sid = start(c)
    path = f"{CHAT}/{sid}"
    assert c.get(path, headers=STUDENT).status_code == 404
    assert c.get(path).status_code == 401
    assert c.get(Q, headers=STUDENT).status_code == 403
    assert c.get(f"{Q}/{sid}", headers=EMP).status_code == 404
    assert c.put(CFG + KEY, json={"reviewer": 4}, headers=EMP).status_code == 403
    text = "电话 138-1234-5678 test@example.com"
    assert send(c, sid, text).json() == send(c, sid, text).json()
    assert send(c, sid).status_code == 409
    assert (
        c.post(
            path + "/messages",
            json={"role": "assistant", "content": "test", "event_id": "abcdefgh"},
            headers=GUEST,
        ).status_code
        == 422
    )
    assert (
        c.post(
            path + "/replies",
            json={
                "content": "test",
                "event_id": "abcdefgh",
                "source": "human",
                "operator_id": 4,
            },
            headers=GUEST,
        ).status_code
        == 401
    )
    result = c.get(path, headers=GUEST)
    assert result.json()["data"]["name"] == "[联系方式已隐藏]"
    assert (
        result.json()["data"]["messages"][0]["content"]
        == "电话 [联系方式已隐藏] [联系方式已隐藏]"
    )
    assert len(result.json()["data"]["messages"]) == 1
    assert (
        c.get(Q, params={"q": "电话", "day": str(now().date())}, headers=ADMIN).json()[
            "data"
        ]["stats"]["all"]
        == 1
    )
    other = start(c, STUDENT)
    assert c.get(CHAT, headers=STUDENT).json()["data"][0]["id"] == other
    assert c.get(f"{CHAT}/{other}", headers=GUEST).status_code == 404


def test_screening_and_scores(env):
    c, store = env
    sid = start(c)
    path = f"{CHAT}/{sid}"
    send(c, sid, "能保证录取吗")
    assert c.get(Q, headers=ADMIN).json()["data"]["stats"]["risk"] == 0
    req = {
        "source": "model",
        "operator_id": 1,
        "primary_model": "model-a",
        "event_id": "reply_001",
        "content": "不能保证录取",
    }
    assert not c.post(path + "/replies", headers=SERVICE, json=req).json()["data"][
        "blocked"
    ]
    req.update(event_id="reply_002", content="保证你能被录取")
    result = c.post(path + "/replies", headers=SERVICE, json=req).json()["data"]
    assert result["blocked"] and req["content"] not in result["content"]
    assert req["content"] not in c.get(path, headers=GUEST).text
    assert req["content"] in c.get(f"{Q}/{sid}", headers=ADMIN).text
    assert c.post(path + "/close", headers=GUEST).json()["data"]["preview"]
    rating = {"stars": 1, "resolved": "no"}
    assert (
        c.post(path + "/ratings" + KEY, json=rating, headers=GUEST).status_code == 409
    )
    c.post(path + "/close" + KEY, headers=GUEST)
    assert c.post(path + "/ratings" + KEY, json=rating, headers=GUEST).is_success
    assert (
        c.post(path + "/ratings" + KEY, json=rating, headers=GUEST).status_code == 409
    )
    start(c)
    stats = c.get(Q, headers=ADMIN).json()["data"]["stats"]
    assert stats["rated"] == stats["low"] == stats["pending"] == 1 and stats["all"] == 2
    with store.session() as db:
        assert len(db.scalars(select(Todo)).all()) == 1
        assert len(db.scalars(select(Log)).all()) == 1


def test_review_reminder_and_retention(env):
    c, store = env
    sid = start(c)
    mid = send(c, sid, "我要投诉").json()["data"]["message_id"]

    def version():
        return c.get(f"{Q}/{sid}", headers=ADMIN).json()["data"]["version"]

    path = f"{Q}/{sid}/reviews"
    fix = {
        "action": "fix",
        "version": version(),
        "category": "知识错误",
        "message_id": mid,
        "note": "核对 FAQ",
        "assignee": 4,
    }
    assert c.post(path, json=fix, headers=ADMIN).json()["data"]["preview"]
    assert c.post(path + KEY, json=fix, headers=ADMIN).is_success
    assert c.post(path + KEY, json=fix, headers=ADMIN).status_code == 409
    t = (now() + timedelta(days=2)).replace(hour=12)
    with store.write() as db:
        db.add(
            Setting(
                name="rule:custom",
                value=Rule(todo_type="custom", mode="deadline").model_dump(),
                updated_by=1,
            )
        )
        assert scan(db, Run(), t)["task_count"] == 1
    result = {
        "action": "submit",
        "category": "整改",
        "version": version(),
        "note": "已修订",
    }
    assert c.post(path + KEY, json=result, headers=ADMIN).status_code == 409
    assert c.post(path + KEY, json=result, headers=EMP).is_success
    assert c.get(f"{Q}/{sid}", headers=EMP).status_code == 404
    assert c.post(
        path + KEY,
        json={"action": "finish", "category": "通过", "version": version()},
        headers=ADMIN,
    ).is_success
    with store.write() as db:
        assert scan(db, Run(), t)["task_count"] == 0
        assert all(task.status == "done" for task in db.scalars(select(Todo)))
        db.add(Chat(session_id="external", status="closed", close_time=now()))
    assert maintain(store, t)["timeout"] == 1
    assert maintain(store, t + timedelta(days=200))["expired"] == 0
    assert maintain(store, t + timedelta(days=370))["expired"] == 1
    with store.session() as db:
        for cls in (Case, Message, Evidence, Annotation):
            assert db.scalar(select(cls)) is None
        assert db.scalar(select(Chat)).session_id == "external"


def test_sampling_and_dsl(env):
    c, store = env
    c.put(CFG + KEY, json=Settings(reviewer=1, sample=100).model_dump(), headers=ADMIN)
    sid = start(c)
    send(c, sid)
    c.post(f"{CHAT}/{sid}/close" + KEY, headers=GUEST)
    assert maintain(store, now(), manual=True)["sampled"] == 1
    assert maintain(store, now(), manual=True)["sampled"] == 0
    dsl = (
        Path(__file__).resolve().parents[3]
        / "dify/wenhao/quality_codex/M2-12_quality_review.yml"
    )
    graph = yaml.safe_load(dsl.read_text(encoding="utf8"))["workflow"]["graph"]
    assert [n["data"]["type"] for n in graph["nodes"]] == ["start", "llm", "end"]
    assert graph["nodes"][-1]["data"]["outputs"][0]["variable"] == "advice"
    assert c.get(P + "web/quality_codex/").is_success


@pytest.mark.parametrize(
    ("status", "model", "expected"),
    [
        ("rejected", "b", 409),
        ("approved", "a", 409),
        ("approved", "b", 200),
        ("offline", "b", 503),
    ],
)
def test_independent_audit(env, monkeypatch, status, model, expected):
    c, store = env
    sid = start(c)
    monkeypatch.setenv("MOCK_BASE_SERVICES", "false")

    def check(url, json, **kwargs):
        assert json["target_table"] == "chat_message" and json["primary_model"] == "a"
        if status == "offline":
            raise httpx.ConnectError("offline")
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "code": 0,
                "data": {
                    "audit_status": status,
                    "audit_model": model,
                    "audit_log_id": 42,
                },
            },
        )

    monkeypatch.setattr(httpx, "post", check)
    req = {
        "source": "model",
        "operator_id": 1,
        "primary_model": "a",
        "event_id": "reply_001",
        "content": "请说明意向地区",
    }
    assert (
        c.post(f"{CHAT}/{sid}/replies", headers=SERVICE, json=req).status_code
        == expected
    )
    with store.session() as db:
        assert db.scalar(select(Evidence.audit_id)) == (42 if expected == 200 else None)


@pytest.mark.parametrize("available", [True, False])
def test_agent_forward(env, monkeypatch, available):
    c, store = env
    sid = start(c)
    monkeypatch.setenv("MOCK_BASE_SERVICES", "false")
    monkeypatch.setenv("WENHAO_AGENT_URL", "https://agent.invalid/reply")
    monkeypatch.setenv("WENHAO_AGENT_KEY", secrets.token_hex())
    requests = []

    def forward(url, json, **kwargs):
        requests.append(json)
        assert json["session_id"] == sid and "13812345678" not in json["content"]
        if not available:
            raise httpx.ReadTimeout("no reply")
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "code": 0,
                "data": {
                    "source": "faq",
                    "citation": "费用 v1",
                    "operator_id": 4,
                    "content": "请提供意向专业",
                },
            },
        )

    monkeypatch.setattr(httpx, "post", forward)
    for _ in range(2):
        assert send(c, sid, "咨询费用 13812345678").is_success
    assert len(requests) == 1
    with store.session() as db:
        case = db.get(Case, sid)
        assert case.stage == ("none" if available else "review")
        assert list(
            db.scalars(select(Evidence.source).order_by(Evidence.message_id))
        ) == ["user", "faq" if available else "fallback"]
