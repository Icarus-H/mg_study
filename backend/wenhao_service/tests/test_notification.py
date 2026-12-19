import itertools
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from wenhao_service import main
from wenhao_service.models import Log
from wenhao_service.services import notifications
from wenhao_service.store import Store

P = "/api/wenhao/"
ADMIN = {"X-Session-Token": "mock_admin"}
USER = {"X-Session-Token": "mock_teacher"}
TASK = {
    "assignee_id": 3,
    "todo_type": "confirmation",
    "related_type": "record",
    "related_id": 21,
    "title": "待确认",
}
RULE = {"todo_type": "confirmation", "mode": "interval", "first_minutes": 0}
NOTICE = {
    "user_id": 3,
    "notification_type": "result",
    "title": "回执",
    "content": "13812345678 a@example.com",
    "idempotency_key": "evt1",
}
START = datetime(2026, 12, 18, 9)


@pytest.fixture
def env(tmp_path, monkeypatch):
    clock = [START]
    monkeypatch.setattr(main, "now", lambda: clock[0])
    monkeypatch.setenv("MOCK_BASE_SERVICES", "true")
    keys = {}
    for scope in ("SERVICE", "NOTIFY", "REMINDER"):
        key = secrets.token_hex()
        monkeypatch.setenv("WENHAO_" + scope + "_KEY", key)
        keys[scope] = {"X-Service-Key": key}
    store = Store("sqlite:///" + (tmp_path / "test.db").as_posix())
    store.install()
    with TestClient(main.create_app(store, schedule=False)) as c:
        yield c, store, keys, clock


def data(response):
    assert response.status_code == 200, response.text
    assert response.json()["code"] == 0
    return response.json()["data"]


def test_access_validation_preview(env):
    c, _, k, _ = env
    assert c.get(P + "todos").status_code == 401
    assert c.get(P + "settings", headers=USER).status_code == 403
    assert c.post(P + "notify/send", headers=ADMIN, json=NOTICE).status_code == 401
    assert c.post(P + "todos", headers=k["NOTIFY"], json=TASK).status_code == 401
    assert c.post(P + "reminders/run", headers=k["NOTIFY"], json={}).status_code == 401
    for bad in [
        {"target_url": "//other"},
        {"channels": ["bad"]},
        {"title": " "},
        {"priority": "urgent"},
    ]:
        r = c.post(P + "notify/send", headers=k["SERVICE"], json=NOTICE | bad)
        assert r.status_code == 422 and r.json()["data"] is None
    data(c.put(P + "rules", headers=ADMIN, json=RULE))
    assert not data(c.get(P + "settings", headers=ADMIN))["rules"]


def test_notify_dedupe_read_template(env):
    c, _, k, _ = env

    def send(body):
        return c.post(P + "notify/send", json=body, headers=k["NOTIFY"])

    with ThreadPoolExecutor(4) as pool:
        assert len({data(r)["log_id"] for r in pool.map(send, [NOTICE] * 5)}) == 1
    assert send(NOTICE | {"title": "另一个事件"}).status_code == 409
    (msg,) = data(c.get(P + "messages", headers=USER))
    assert msg["content"] == "138****5678 [邮箱已隐藏]"
    assert not data(c.get(P + "messages", headers=ADMIN))
    path = P + "messages/1/read"
    assert c.post(path, headers=ADMIN).status_code == 404
    data(c.post(path, headers=USER))
    assert data(c.get(P + "todos/summary", headers=USER))["unread"] == 0
    data(
        c.put(
            P + "templates?confirm=true",
            headers=ADMIN,
            json={"code": "alert", "title": "测试", "content": "{count} 条"},
        )
    )
    args = {
        "notification_type": "result",
        "user_id": 3,
        "template_code": "alert",
        "channel": "system",
    }
    assert send(args).status_code == 422
    data(send(args | {"variables": {"count": 2}}))
    assert data(c.get(P + "messages", headers=USER))[0]["content"] == "2 条"


def test_scan_group_close_and_cancel(env):
    c, store, k, clock = env

    def run(dry=False):
        return data(
            c.post(P + "reminders/run", headers=k["REMINDER"], json={"dry_run": dry})
        )

    for i in (21, 21, 22):
        data(c.post(P + "todos", headers=k["SERVICE"], json=TASK | {"related_id": i}))
    data(c.put(P + "rules?confirm=true", headers=ADMIN, json=RULE))
    assert run(True)["task_count"] == 2
    assert run()["batch_count"] == 1
    assert run()["task_count"] == 0
    store.drain(clock[0])
    (msg,) = data(c.get(P + "messages", headers=USER))
    assert "2 条" in msg["content"]
    data(c.post(P + "messages/1/read", headers=USER))
    assert data(c.get(P + "todos/summary", headers=USER))["open"] == 2
    assert not data(c.get(P + "todos", headers=ADMIN))
    assert run()["task_count"] == 0
    clock[0] += timedelta(hours=2)
    assert run()["task_count"] == 2
    for i, status in [(1, "done"), (2, "cancelled")]:
        path = P + "todos/" + str(i)
        assert data(c.patch(path, json={"status": status}, headers=k["SERVICE"]))[
            "preview"
        ]
        data(
            c.patch(
                path, json={"status": status, "confirmed": True}, headers=k["SERVICE"]
            )
        )
        assert data(c.get(path + "/history", headers=USER))[0]["action"] == status
        assert c.get(path + "/history", headers=ADMIN).status_code == 404
    store.drain(clock[0])
    assert len(data(c.get(P + "messages", headers=USER))) == 1
    assert data(c.get(P + "deliveries", headers=ADMIN))[0]["error"].startswith("已停止")
    assert not run()["task_count"]


@pytest.mark.parametrize("timeout", [False, True])
def test_scheduler_workflow_callback(env, monkeypatch, timeout):
    c, store, k, clock = env
    monkeypatch.setenv("DIFY_WENHAO_REMINDER_API_KEY", secrets.token_hex())
    monkeypatch.setenv("DIFY_BASE_URL", "https://example.invalid/v1")
    data(c.post(P + "todos", headers=k["SERVICE"], json=TASK))
    data(c.put(P + "rules?confirm=true", headers=ADMIN, json=RULE))
    calls = []

    def invoke(url, **kwargs):
        assert url.endswith("/v1/workflows/run")
        assert kwargs["json"]["inputs"] == {"mode": "dispatch", "todo_type": "all"}
        calls.append(url)
        if timeout:
            raise httpx.ReadTimeout("timeout")
        result = data(
            c.post(P + "reminders/run", headers=k["REMINDER"], json={"dry_run": False})
        )
        assert result["task_count"] == 1
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"data": {"status": "succeeded", "outputs": {"status": "queued"}}},
        )

    monkeypatch.setattr(main.httpx, "post", invoke)
    for _ in range(2):
        main.dispatch_due(store, clock[0])
        store.drain(clock[0])
    assert len(calls) == 1
    assert len(data(c.get(P + "messages", headers=USER))) == 1


@pytest.mark.parametrize(
    "options,minutes",
    [
        ({"mode": "daily", "at": "10:00"}, 60),
        ({"mode": "deadline", "before_minutes": 30}, 90),
        ({"first_minutes": 25}, 25),
    ],
)
def test_time_modes(env, options, minutes):
    c, store, k, clock = env
    data(
        c.post(
            P + "todos",
            headers=k["SERVICE"],
            json=TASK | {"due_time": "2026-12-18T11:00:00+08:00"},
        )
    )
    data(
        c.put(
            P + "rules?confirm=true",
            headers=ADMIN,
            json=RULE | options | {"daily_limit": 1},
        )
    )
    for m, expected in [(minutes - 1, 0), (minutes, 1), (minutes + 150, 0)]:
        clock[0] = START + timedelta(minutes=m)
        assert (
            data(
                c.post(
                    P + "reminders/run", headers=k["SERVICE"], json={"dry_run": False}
                )
            )["task_count"]
            == expected
        )
        store.drain(clock[0])


def test_quiet_and_limit(env):
    c, store, k, clock = env

    def send(i):
        return data(
            c.post(
                P + "notify/send",
                headers=k["SERVICE"],
                json=NOTICE | {"idempotency_key": str(i)},
            )
        )["send_status"]

    data(c.put(P + "policy?confirm=true", headers=ADMIN, json={"hourly_limit": 1}))
    clock[0] = START.replace(hour=23)
    assert send(1) == "pending"
    clock[0] += timedelta(hours=9)
    store.drain(clock[0])
    assert send(2) == "pending"
    clock[0] += timedelta(hours=1)
    store.drain(clock[0])
    assert len(data(c.get(P + "messages", headers=USER))) == 2


def test_retry_only_failed_channel(env, monkeypatch):
    c, store, k, clock = env
    monkeypatch.setenv("MOCK_BASE_SERVICES", "false")
    monkeypatch.setenv("WENHAO_CHANNEL_URL", "https://example.invalid/notify")
    monkeypatch.setenv("WENHAO_CHANNEL_KEY", secrets.token_hex())
    attempts = []

    def fail(url, **kw):
        attempts.append(kw["headers"]["Idempotency-Key"])
        assert kw["json"]["channel"] == "wecom"
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(notifications.httpx, "post", fail)
    receipt = data(
        c.post(
            P + "notify/send",
            headers=k["SERVICE"],
            json=NOTICE | {"channels": ["system", "wecom"]},
        )
    )
    assert receipt["send_status"] == "partial"
    for m in (1, 6, 21, 30):
        store.drain(clock[0] + timedelta(minutes=m))
    assert len(attempts) == 4 and len(set(attempts)) == 1
    with store.session() as db:
        assert db.get(Log, 2).status == "failed" and db.get(Log, 2).retry_count == 3
        assert db.get(Log, 1).retry_count == 0
    monkeypatch.setenv("MOCK_BASE_SERVICES", "true")
    assert data(c.post(P + "deliveries/2/retry?confirm=true", headers=ADMIN))[
        "deliveries"
    ][0]["mock"]


@pytest.mark.parametrize("notice", [True, False])
def test_dify_contract(env, notice):
    c, store, k, clock = env
    data(c.post(P + "todos", headers=k["SERVICE"], json=TASK))
    data(c.put(P + "rules?confirm=true", headers=ADMIN, json=RULE))
    file = "M0-08_notification_center.yml" if notice else "M3-10_todo_reminder.yml"
    workflow = yaml.safe_load((main.ROOT / "dify" / "wenhao" / file).read_text("utf8"))[
        "workflow"
    ]
    graph = workflow["graph"]
    nodes = graph["nodes"]
    assert [(e["source"], e["target"]) for e in graph["edges"]] == [
        (a["id"], b["id"]) for a, b in itertools.pairwise(nodes)
    ]

    def call(i, **kwargs):
        ns = {}
        exec(nodes[i]["data"]["code"], ns)  # noqa: S102 - test the two versioned workflow nodes
        return ns["main"](**kwargs)

    start = (
        {"payload_json": json.dumps(NOTICE)}
        if notice
        else {"mode": "dispatch", "todo_type": "all"}
    )
    req = call(1, **start)
    http = nodes[2]["data"]
    assert workflow["environment_variables"][0]["name"] in http["headers"]
    response = c.post(
        http["url"].split(":8000")[1],
        json=json.loads(req["request"]),
        headers=k["NOTIFY" if notice else "REMINDER"],
    )
    assert call(3, body=response.text)["status"] == ("sent" if notice else "queued")
    assert call(3, body="error")["status"] == "error"
    store.drain(clock[0])
    assert len(data(c.get(P + "messages", headers=USER))) == 1


def test_admin_preview_and_scoped_users(env, monkeypatch):
    c, _, k, _ = env
    manager = {"X-Session-Token": "mock_manager"}
    monkeypatch.setenv("WENHAO_MANAGER_IDS", "")
    assert c.get(P + "settings", headers=manager).status_code == 403
    monkeypatch.setenv("WENHAO_MANAGER_IDS", "2")
    data(c.put(P + "rules?confirm=true", json=RULE, headers=manager))
    data(c.post(P + "todos", headers=k["SERVICE"], json=TASK))
    assert c.post(P + "rules/run", headers=USER, json={}).status_code == 403
    assert data(c.post(P + "rules/run", headers=manager, json={}))["task_count"] == 1
    assert not data(c.get(P + "deliveries", headers=manager))
    assert c.post(P + "demo/1/finish?confirm=true", headers=ADMIN).status_code == 404
    data(
        c.patch(
            P + "todos/1",
            headers=k["SERVICE"],
            json={"assignee_id": 1, "status": "pending", "confirmed": True},
        )
    )
    assert not data(c.get(P + "todos", headers=USER))
    assert len(data(c.get(P + "todos", headers=ADMIN))) == 1
