"""End-to-end outbox tests with the real MySQL queue and a manually ticked worker."""

import hashlib
import json
import secrets
from time import monotonic, sleep
from unittest.mock import Mock

import httpx
import pytest

from app.adapters.base import BaseConnectorAdapter, DeliveryFailure
from app.clients.notification import notify
from app.core.config import settings
from app.core.db import transaction
from app.repositories.integration import log_by_id
from app.services.integration import process_one

API = "/api/junqin/integration"


def _finish(job_id):
    deadline = monotonic() + 12
    while monotonic() < deadline:
        if not process_one():
            sleep(0.03)
        with transaction() as db:
            row = log_by_id(db, job_id)
        if row["status"] in ("success", "failed"):
            return row
    pytest.fail(f"同步任务 {job_id} 未在预期时间内产生回执")


@pytest.mark.parametrize("role", ["student", "employee", "team_leader"])
def test_operations_admin_only(client, headers, role):
    identity = headers(role)
    assert client.get(f"{API}/health", headers=identity).status_code == 403
    assert client.get(f"{API}/logs", headers=identity).status_code == 403
    assert client.post(f"{API}/reconcile", headers=identity).status_code == 403
    denied = client.patch(
        f"{API}/connectors/oa", headers=identity, json={"sim_behavior": "error"}
    )
    assert denied.status_code == 403


@pytest.mark.parametrize("fault", ["error", "timeout"])
def test_retries_and_compensation(client, headers, fault):
    # Drain prior business events before enabling the fault on this shared test channel.
    while process_one():
        pass
    admin = headers("admin")
    config_url = f"{API}/connectors/oa"
    channels = client.get(f"{API}/health", headers=admin).json()["data"]["connectors"]
    assert {c["connector_code"] for c in channels} == {
        "oa",
        "crm",
        "academic",
        "wechat_mp",
        "sms_email",
    }
    request = {"connector_code": "oa", "idempotency_key": secrets.token_hex(12)}
    try:
        changed = client.patch(config_url, headers=admin, json={"sim_behavior": fault})
        assert changed.json()["data"]["sim_behavior"] == fault
        first = client.post(f"{API}/sync", headers=admin, json=request).json()["data"]
        assert first["status"] == "pending" and first["attempt_count"] == 0
        again = client.post(f"{API}/sync", headers=admin, json=request).json()["data"]
        assert again["id"] == first["id"]
        failed = _finish(first["id"])
        assert failed["status"] == "failed" and failed["reconcile_status"] == "mismatch"
        assert failed["attempt_count"] == 4 and failed["retry_count"] == 3
        assert [item["status"] for item in failed["attempt_log"]] == [
            "retrying",
            "retrying",
            "retrying",
            "failed",
        ]
        assert ("超时" if fault == "timeout" else "故障") in failed["error_message"]
        assert "request_payload" not in failed and "idempotency_key" not in failed
    finally:
        reset = client.patch(config_url, headers=admin, json={"sim_behavior": "normal"})
        assert reset.status_code == 200

    receipt = client.post(
        f"{API}/reconcile", headers=admin, json={"connector_code": "oa"}
    )
    assert receipt.json()["data"]["requeued"] == 1
    done = _finish(first["id"])
    assert done["status"] == "success" and done["reconcile_status"] == "matched"
    repeated = client.post(f"{API}/sync", headers=admin, json=request).json()["data"]
    assert repeated["id"] == first["id"] and repeated["attempt_count"] == 5
    logs = client.get(f"{API}/logs", headers=admin).json()["data"]
    assert [log["id"] for log in logs if log["key_hint"] == first["key_hint"]] == [
        first["id"]
    ]


@pytest.mark.parametrize(
    ("channel", "code"),
    [
        ("system", None),
        ("sms", "sms_email"),
        ("email", "sms_email"),
        ("wechat", "wechat_mp"),
    ],
)
def test_local_notification_bridge(client, headers, channel, code):
    uid = client.get("/api/junqin/auth/me", headers=headers("student")).json()["data"][
        "user_id"
    ]
    with transaction() as db:
        nid = notify(db, uid, "申请进度", "进度已更新", "demo", uid, channel)
        db.execute(
            "SELECT id, connector_code FROM integration_sync_log WHERE biz_type='notification_log' AND biz_id=%s",
            (nid,),
        )
        job = db.fetchone()
    if code:
        assert job["connector_code"] == code
        assert _finish(job["id"])["status"] == "success"
    else:
        assert job is None
    with transaction() as db:
        db.execute(
            "SELECT status,send_time,retry_count FROM notification_log WHERE id=%s",
            (nid,),
        )
        row = db.fetchone()
        assert row["status"] == "sent" and row["send_time"] and not row["retry_count"]


@pytest.mark.parametrize(
    ("related_id", "target_url", "optional"),
    [
        (None, None, {}),
        (0, "/wechat_app/", {"target_url": "/wechat_app/"}),
        (-1, "  ", {}),
        (5, "", {"related_id": 5}),
    ],
)
def test_remote_notification_after_commit(
    client, headers, monkeypatch, related_id, target_url, optional
):
    while process_one():
        pass
    uid = client.get("/api/junqin/auth/me", headers=headers("student")).json()["data"][
        "user_id"
    ]
    remote = Mock(
        return_value=httpx.Response(
            200, json={"code": 0, "data": {"send_status": "sent"}}
        )
    )
    monkeypatch.setattr(settings, "mock_base_services", False)
    monkeypatch.setattr(settings, "notification_url", "https://notify.invalid/send")
    monkeypatch.setattr(settings, "wenhao_notify_key", secrets.token_hex())
    monkeypatch.setattr(httpx, "post", remote)
    expected = {
        "user_id": uid,
        "title": "服务进度",
        "content": "完成",
        "related_type": "demo",
        "notification_type": "business",
        "channels": ["wechat"],
        **optional,
    }
    with transaction() as db:
        job_id = notify(
            db, uid, "服务进度", "完成", "demo", related_id, "wechat", target_url
        )
        db.execute(
            "SELECT request_payload, idempotency_key FROM integration_sync_log WHERE id=%s",
            (job_id,),
        )
        job = db.fetchone()
        assert json.loads(job["request_payload"]) == expected
        db.execute(
            "SELECT id FROM notification_log WHERE title='服务进度' AND related_type='demo'"
        )
        assert not db.fetchone()
        # Uncommitted rows must not be delivered by a second connection.
        assert not process_one()
    remote.assert_not_called()
    assert _finish(job_id)["status"] == "success"
    remote.assert_called_once()
    assert remote.call_args.args == (settings.notification_url,)
    request = remote.call_args.kwargs
    key = job["idempotency_key"]
    assert key and request["headers"]["Idempotency-Key"] == key
    assert request["headers"]["X-Service-Key"] == settings.wenhao_notify_key
    assert request["json"] == {**expected, "idempotency_key": key}


@pytest.mark.parametrize(
    ("status", "details"),
    [
        ("sent", ["sent"]),
        ("pending", []),
        ("pending", ["pending"]),
        ("partial", ["sent", "pending"]),
        ("failed", ["sent"]),
        ("sent", ["failed"]),
        ("partial", ["pending", "failed"]),
    ],
)
def test_remote_notification_receipt(monkeypatch, caplog, status, details):
    data = {"send_status": status, "deliveries": [{"send_status": s} for s in details]}
    remote = Mock(return_value=httpx.Response(200, json={"code": 0, "data": data}))
    monkeypatch.setattr(httpx, "post", remote)
    monkeypatch.setattr(settings, "wenhao_notify_key", "")
    adapter = BaseConnectorAdapter({"timeout_ms": 300}, 0)
    # Existing jobs can still contain a blank URL.
    payload = {"target_url": "  " if details else None}
    if status == "failed" or "failed" in details:
        with pytest.raises(DeliveryFailure, match="通知中心投递失败"):
            adapter.deliver("key", "remote_notify", 0, payload)
    else:
        adapter.deliver("key", "remote_notify", 0, payload)
        if "pending" in details:
            assert any(record.levelname == "WARNING" for record in caplog.records)
    assert "target_url" not in remote.call_args.kwargs["json"]
    assert "X-Service-Key" not in remote.call_args.kwargs["headers"]


@pytest.mark.parametrize(
    "result",
    [
        [],
        {"code": 1, "data": {"send_status": "sent"}},
        {"code": 0, "data": []},
        {"code": 0, "data": {}},
        {"code": 0, "data": {"send_status": "partial", "deliveries": []}},
    ],
)
def test_remote_notification_invalid_response(monkeypatch, result):
    monkeypatch.setattr(
        httpx, "post", Mock(return_value=httpx.Response(200, json=result))
    )
    adapter = BaseConnectorAdapter({"timeout_ms": 300}, 0)
    with pytest.raises(DeliveryFailure, match="通知中心未接受消息"):
        adapter.deliver("key", "remote_notify", 0, {})


def test_wechat_signature(client, monkeypatch):
    token = secrets.token_hex(16)
    monkeypatch.setattr(settings, "wechat_token", token)
    timestamp, nonce = "1720", "hello"
    expected = hashlib.sha1(
        "".join(sorted([token, timestamp, nonce])).encode()
    ).hexdigest()
    params = {
        "signature": expected,
        "timestamp": timestamp,
        "nonce": nonce,
        "echostr": "verify",
    }
    path = "/api/junqin/wechat/callback"
    assert client.get(path, params=params).status_code == 403
    monkeypatch.setattr(settings, "wechat_mode", "WECHAT_SANDBOX")
    assert client.get(path, params=params).text == "verify"
    assert client.post(path, params=params).text == "success"
    assert client.get(path, params={**params, "nonce": "invalid"}).status_code == 403


def test_connector_auth_and_mapping(monkeypatch):
    config = {
        "mode": "REMOTE_HTTP",
        "connector_code": "crm",
        "auth_type": "bearer",
        "enabled": True,
        "max_retries": 0,
        "sim_behavior": "normal",
        "timeout_ms": 300,
        "sim_delay_ms": 0,
        "base_url": "https://crm.invalid/sync",
    }
    remote = Mock(return_value=httpx.Response(200))
    monkeypatch.setattr(httpx, "post", remote)
    adapter = BaseConnectorAdapter(config, 0)
    monkeypatch.setattr(settings, "connector_tokens", {})
    assert adapter.execute_with_resilience("probe", "manual", 0, {}).status == "failed"
    remote.assert_not_called()
    token = secrets.token_hex()
    monkeypatch.setattr(settings, "connector_tokens", {"crm": token})
    assert adapter.execute_with_resilience("probe", "manual", 0, {}).status == "success"
    request = remote.call_args.kwargs
    assert request["headers"]["Authorization"] == f"Bearer {token}"
    assert request["json"] == {"biz_type": "manual", "biz_id": 0, "payload": {}}
