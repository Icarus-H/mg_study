from time import monotonic, sleep
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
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


@pytest.mark.parametrize(
    ("decision", "status", "model", "expected"),
    [
        ("approved", 200, "independent", 200),
        ("rejected", 200, "independent", 403),
        ("approved", 503, "independent", 503),
        ("approved", 200, settings.primary_model, 503),
    ],
)
def test_remote_audit(client, headers, monkeypatch, decision, status, model, expected):
    s = headers("student")
    monkeypatch.setattr(settings, "mock_base_services", False)
    remote = Mock(
        return_value=httpx.Response(
            status,
            request=httpx.Request("POST", settings.audit_url),
            json={
                "code": 0,
                "message": "ok",
                "data": {
                    "audit_status": decision,
                    "audit_log_id": 1,
                    "audit_model": model,
                    "audit_reason": "审计意见",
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
    remote.assert_called_once()
    assert remote.call_args.args == (settings.audit_url,)
    event = remote.call_args.kwargs["json"]
    assert event["action_type"] == "db_write" and event["operator_id"] == 5
    assert (
        event["module_name"] == "M4-01"
        and event["payload"]["data"]["reason"] == "签证预约"
    )
    assert len(client.get(path, headers=s).json()["data"]) == len(before) + int(
        expected == 200
    )
    with transaction() as db:
        db.execute("SELECT * FROM ai_audit_log ORDER BY id")
        assert db.fetchall() == logs
