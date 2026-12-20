import re
import secrets
from time import monotonic, sleep
from unittest.mock import Mock

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.clients.audit import remote as remote_audit
from app.core.config import Settings, settings
from app.core.db import transaction
from app.main import app


def test_background_scan_and_cancel_todo(headers, monkeypatch):
    s, t = headers("student"), headers("team_leader")
    monkeypatch.setattr(settings, "scan_interval", 1)
    with transaction() as db:
        db.execute("SELECT id FROM todo_item WHERE assignee_id=3")
        baseline = {row["id"] for row in db.fetchall()}
    with TestClient(app) as live:
        deadline = monotonic() + 6
        tasks = []
        while monotonic() < deadline:
            tasks = live.get("/api/junqin/todos", headers=t).json()["data"]
            tasks = [task for task in tasks if task["id"] not in baseline]
            if tasks:
                break
            sleep(0.1)
        assert len(tasks) == 2
        item = next(x for x in tasks if x["todo_type"] == "leave_approval")
        path = f"/api/junqin/leave/requests/{item['related_id']}/cancel"
        assert live.post(path, headers=s, json={"version": 1}).status_code == 200
        with transaction() as db:
            db.execute(
                "SELECT status,completed_time FROM todo_item WHERE id=%s", (item["id"],)
            )
            task = db.fetchone()
            assert task["status"] == "cancelled" and task["completed_time"]


def test_remote_settings(monkeypatch):
    for name in ("WENHAO_NOTIFY_KEY", "JUNJIE_AUDIT_TOKEN", "AUDIT_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)
    key, token = secrets.token_hex(), secrets.token_hex()
    monkeypatch.setenv("WENHAO_SERVICE_KEY", key)
    monkeypatch.setenv("AUDIT_SERVICE_TOKEN", token)
    config = Settings(_env_file=None)
    assert config.wenhao_notify_key == key and config.junjie_audit_token == token
    assert config.audit_timeout == 15.0
    assert key not in repr(config) and token not in repr(config)


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ({"code": 4003, "message": "需要复核", "data": None}, 403),
        ({"code": 5000, "data": {}}, 503),
        (
            {
                "code": 0,
                "data": {
                    "audit_status": "approved",
                    "audit_model": "other",
                    "audit_log_id": 0,
                },
            },
            503,
        ),
    ],
)
def test_remote_audit_incomplete_response(monkeypatch, result, expected):
    post = Mock(return_value=httpx.Response(200, json=result))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(settings, "junjie_audit_token", "")
    with pytest.raises(HTTPException) as exc:
        remote_audit({"primary_model": "primary"})
    assert exc.value.status_code == expected
    if expected == 403:
        assert exc.value.detail == "需要复核"
    assert "X-Audit-Token" not in post.call_args.kwargs["headers"]


@pytest.mark.parametrize(
    ("decision", "status", "model", "expected"),
    [
        ("approved", 200, "independent", 200),
        ("rejected", 200, "independent", 403),
        ("pending", 200, "independent", 403),
        ("rejected", 403, "independent", 403),
        ("pending", 403, "independent", 403),
        ("approved", 503, "independent", 503),
        ("approved", 200, "", 503),
        ("approved", 200, settings.primary_model, 503),
    ],
)
def test_remote_audit(client, headers, monkeypatch, decision, status, model, expected):
    s = headers("student")
    monkeypatch.setattr(settings, "mock_base_services", False)
    token = secrets.token_hex()
    monkeypatch.setattr(settings, "junjie_audit_token", token)
    monkeypatch.setattr(settings, "audit_timeout", 21.5)
    remote = Mock(
        return_value=httpx.Response(
            status,
            request=httpx.Request("POST", settings.audit_url),
            json={
                "code": 4003 if status == 403 else 0,
                "message": "未放行" if status == 403 else "ok",
                "data": {
                    "audit_status": decision,
                    "audit_log_id": 1,
                    "audit_model": model,
                    "audit_reason": None
                    if status == 200 and decision == "pending"
                    else f"审计意见 {decision} 13800000001",
                },
            },
        )
    )
    monkeypatch.setattr(httpx, "post", remote)
    body = {
        "leave_type": "personal",
        "start_time": "2027-01-02T09:00",
        "end_time": "2027-01-02T12:00",
        "reason": "签证预约",
    }
    path = "/api/junqin/leave/requests"
    before = client.get(path, headers=s).json()["data"]
    with transaction() as db:
        db.execute("SELECT * FROM ai_audit_log ORDER BY id")
        logs = db.fetchall()
    result = client.post(path, json=body, headers=s)
    assert result.status_code == expected
    assert result.json()["code"] == {200: 0, 403: 4003, 503: 5000}[expected]
    if expected == 403:
        assert result.json()["message"] == (
            "独立审计待定，未放行"
            if status == 200 and decision == "pending"
            else f"审计意见 {decision} 138****0001"
        )
    remote.assert_called_once()
    assert remote.call_args.args == (settings.audit_url,)
    assert remote.call_args.kwargs["headers"]["X-Audit-Token"] == token
    assert remote.call_args.kwargs["timeout"] == 21.5
    event = remote.call_args.kwargs["json"]
    assert re.fullmatch(r"junqin-[0-9a-f]{24}", event["request_id"])
    assert "target_id" not in event
    assert event["action_type"] == "db_write" and event["operator_id"] == 5
    assert event["payload"]["operator_role"] == "student"
    assert event["payload"]["student_id"]
    context = event["context_text"]
    assert 0 < len(context) <= 4000
    assert "operator_id=5" in context and "role_code=student" in context
    assert f"student_id={event['payload']['student_id']}" in context
    assert "单行" in context and "新建单条记录" in context
    assert "用户本人表单直接提交" in context
    assert (
        event["module_name"] == "M4-01"
        and event["payload"]["data"]["reason"] == "签证预约"
    )
    assert len(client.get(path, headers=s).json()["data"]) == len(before) + int(
        expected == 200
    )
    if expected == 200:
        item_id = result.json()["data"]["id"]
        cancel = client.post(f"{path}/{item_id}/cancel", headers=s, json={"version": 1})
        assert cancel.status_code == 200
        update = remote.call_args.kwargs["json"]
        assert update["target_id"] == item_id
        assert f"target_id={item_id}" in update["context_text"]
        assert update["request_id"] != event["request_id"]
    with transaction() as db:
        db.execute("SELECT * FROM ai_audit_log ORDER BY id")
        assert db.fetchall() == logs
