import logging
import secrets
from unittest.mock import Mock

import httpx
import pytest
from pymysql.err import OperationalError

from app.adapters import wechat
from app.adapters.base import DeliveryFailure
from app.core.config import settings
from app.core.db import transaction
from app.repositories import accounts
from app.repositories.business import LEAVE, SCORE, TICKET
from app.services import auth, business
from app.services.integration import process_one

PATH = "/api/junqin/leave/requests"
FORM = {
    "leave_type": "personal",
    "start_time": "2027-02-01T09:00",
    "end_time": "2027-02-01T12:00",
    "reason": "办理证件",
}


@pytest.mark.parametrize(
    "table,view,kind",
    [
        (LEAVE, "leave", "business"),
        (LEAVE, "leave", "leave_approval"),
        (TICKET, "feedback", "business"),
        (TICKET, "feedback", "complaint_follow"),
        (SCORE, "scores", "business"),
    ],
)
@pytest.mark.parametrize(
    "role,prefix",
    [("student", "/portal/#student/"), ("team_leader", "/workbench/#manage/")],
)
def test_business_inbox(monkeypatch, table, view, kind, role, prefix):
    monkeypatch.setattr(settings, "mock_base_services", False)
    monkeypatch.setattr(settings, "wenhao_notify_key", secrets.token_hex())
    post = Mock(
        return_value=httpx.Response(
            200, json={"code": 0, "data": {"send_status": "sent"}}
        )
    )
    monkeypatch.setattr(httpx, "post", post)
    with transaction() as db:
        uid = accounts.find_account(db, username=auth.ACCOUNTS[role])["user_id"]
        business.inform(db, uid, table, 12, "业务提醒", "查看详情", kind)
        post.assert_not_called()
    assert process_one()
    post.assert_called_once()
    args = post.call_args.kwargs
    assert post.call_args.args == (settings.notification_url,)
    assert args["headers"]["X-Service-Key"] == settings.wenhao_notify_key
    assert args["json"] == {
        "title": "业务提醒",
        "content": "查看详情",
        "user_id": uid,
        "notification_type": kind,
        "related_type": table,
        "related_id": 12,
        "channels": ["system"],
        "target_url": prefix + view,
        "idempotency_key": args["headers"]["Idempotency-Key"],
    }


def test_remote_timeout_does_not_undo_or_repeat_write(
    client, headers, monkeypatch, caplog
):
    student = headers("student")
    monkeypatch.setattr(settings, "mock_base_services", False)
    monkeypatch.setattr(business, "audit", Mock(return_value=None))
    post = Mock(side_effect=httpx.ReadTimeout("timeout"))
    monkeypatch.setattr(httpx, "post", post)
    form = dict(FORM, idempotency_key=secrets.token_hex())
    row = client.post(PATH, json=form, headers=student).json()["data"]
    assert process_one()
    assert "通知异常" in caplog.text
    assert (
        client.post(PATH, json=form, headers=student).json()["data"]["id"] == row["id"]
    )
    with transaction() as db:
        db.execute(
            "SELECT status FROM integration_sync_log WHERE biz_type='remote_notify' AND status='retrying'"
        )
        assert len(db.fetchall()) == 1
        db.execute(
            "UPDATE integration_sync_log SET next_attempt_at=NOW() WHERE status='retrying'"
        )
    post.side_effect = None
    post.return_value = httpx.Response(
        200, json={"code": 0, "data": {"send_status": "sent"}}
    )
    assert process_one() and not process_one()
    assert post.call_args_list[0] == post.call_args_list[1]
    assert (
        client.get(f"{PATH}/{row['id']}", headers=student).json()["data"]["status"]
        == "pending"
    )


@pytest.mark.parametrize("enabled", [True, False])
def test_wecom_secondary_failure_no_inbox_replay(monkeypatch, enabled):
    monkeypatch.setattr(settings, "mock_base_services", False)
    monkeypatch.setattr(settings, "wecom_enabled", True)
    monkeypatch.setattr(settings, "wecom_business_push", enabled)
    monkeypatch.setattr(wechat, "wecom_userid", lambda db, uid: "test")
    push = Mock(side_effect=DeliveryFailure("failed"))
    monkeypatch.setattr(wechat.wecom, "push", push)
    post = Mock(
        return_value=httpx.Response(
            200, json={"code": 0, "data": {"send_status": "sent"}}
        )
    )
    monkeypatch.setattr(httpx, "post", post)
    with transaction() as db:
        business.inform(db, 5, LEAVE, 12, "审批", "查看")
    assert process_one()
    assert push.call_count == int(enabled)
    post.assert_called_once()
    with transaction() as db:
        db.execute("SELECT status FROM integration_sync_log ORDER BY id DESC LIMIT 1")
        assert db.fetchone()["status"] == "success"


def test_mock_and_local_queue_failure(client, headers, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    student = headers("student")
    post = Mock()
    monkeypatch.setattr(httpx, "post", post)
    assert client.post(PATH, json=FORM, headers=student).status_code == 200
    assert "[MOCK] 通知" in caplog.text
    monkeypatch.setattr(
        "app.clients.notification.enqueue",
        Mock(side_effect=OperationalError(1146, "test")),
    )
    row = client.post(PATH, json=FORM, headers=student).json()["data"]
    assert "通知入队失败" in caplog.text
    assert client.get(f"{PATH}/{row['id']}", headers=student).status_code == 200
    with transaction() as db:
        db.execute(
            "SELECT id FROM notification_log WHERE related_type=%s AND related_id=%s",
            (LEAVE, row["id"]),
        )
        assert not db.fetchone()
    post.assert_not_called()


@pytest.mark.parametrize("self_service", [False, True])
def test_activation_notifies_once_after_promotion(client, headers, self_service):
    teacher = headers("team_leader")
    path = "/api/junqin/workbench/students/enroll"
    profile = client.post(
        "/api/junqin/portal/register",
        json={
            "phone": f"1880000921{int(self_service)}",
            "real_name": "学籍测试",
            "password": secrets.token_hex(),
        },
    ).json()["data"]
    uid = profile["user_id"]
    form = {"user_id": uid, "issue_binding_code_only": self_service}
    if self_service:
        result = client.post(path, headers=teacher, json=form).json()["data"]
        form = {"binding_code": result["binding_code"]}
        path = "/api/junqin/portal/activate-student"
        teacher = {"X-Session-Token": profile["session_token"]}
    assert client.post(
        path, headers=teacher, json=dict(form, preview_only=True)
    ).is_success
    with transaction() as db:
        assert not db.execute(
            "SELECT id FROM notification_log WHERE user_id=%s", (uid,)
        )
    result = client.post(path, headers=teacher, json=form).json()["data"]
    assert not client.post(path, headers=teacher, json=form).is_success
    with transaction() as db:
        assert (
            db.execute(
                """SELECT id FROM notification_log WHERE user_id=%s AND related_type='student_info'
            AND related_id=%s AND channel='system' AND target_url='/portal/#student'""",
                (uid, result["student_id"]),
            )
            == 1
        )


def test_failed_enqueue_keeps_reminder_due(client, headers, monkeypatch):
    admin = headers("admin")
    monkeypatch.setattr(settings, "mock_base_services", False)
    path = "/api/junqin/scheduler/scan"
    with transaction() as db:
        db.execute("SELECT COALESCE(MAX(id),0) AS last_id FROM integration_sync_log")
        last_id = db.fetchone()["last_id"]
    with monkeypatch.context() as patch:
        patch.setattr(
            "app.clients.notification.enqueue",
            Mock(side_effect=OperationalError(1146, "test")),
        )
        assert client.post(path, headers=admin).json()["data"] == {
            "leave_approval": 0,
            "complaint_follow": 0,
        }
    counts = client.post(path, headers=admin).json()["data"]
    assert min(counts.values()) >= 1
    assert not any(client.post(path, headers=admin).json()["data"].values())
    with transaction() as db:
        db.execute(
            """SELECT request_payload->>'$.title' AS title FROM integration_sync_log
            WHERE id>%s AND biz_type='remote_notify'
            AND request_payload->>'$.notification_type'='complaint_follow'""",
            (last_id,),
        )
        assert db.rowcount == counts["complaint_follow"]
        assert all(row["title"].startswith("投诉待跟进") for row in db.fetchall())


def test_resolution_does_not_claim_failed_notification(client, headers, monkeypatch):
    path = "/api/junqin/feedback/tickets"
    row = client.post(
        path, headers=headers("student"), json={"content": "接机时间"}
    ).json()["data"]
    path += f"/{row['id']}"
    teacher = headers("team_leader")
    assert client.patch(
        path, headers=teacher, json={"version": 1, "status": "processing"}
    ).is_success
    monkeypatch.setattr(
        "app.clients.notification.enqueue",
        Mock(side_effect=OperationalError(1146, "test")),
    )
    result = client.patch(
        path,
        headers=teacher,
        json={"version": 2, "status": "resolved", "solution": "已安排接机"},
    ).json()["data"]
    assert result["status"] == "resolved" and not result["is_notified"]


def test_chat_confirmation_and_rejection_audit(client, headers, monkeypatch):
    student, teacher = headers("student"), headers("team_leader")
    check = Mock(wraps=business.audit)
    monkeypatch.setattr(business, "audit", check)
    endpoint = "/api/junqin/internal/dify/execute"

    def command(who, action, params=None):
        return client.post(
            endpoint,
            headers=who,
            json={
                "query": "确认" if action == "confirm" else "请假",
                "action": action,
                "params": params or {},
            },
        )

    assert command(student, "leave_create", FORM).is_success
    check.assert_not_called()
    result = command(student, "confirm").json()["data"]["answer"]
    item = int(result.split("#")[1].rstrip("。"))
    assert check.call_args.kwargs["confirmed"]
    assert command(student, "confirm").status_code == 409
    assert command(
        teacher,
        "leave_preview",
        {"id": item, "status": "rejected", "approval_comment": "请补交证明"},
    ).is_success
    assert command(teacher, "confirm").is_success
    assert check.call_args.args[3] == "reject"
    assert check.call_args.args[4]["before"] == {"status": "pending"}
    assert command(teacher, "confirm").status_code == 409
    assert check.call_count == 2
    with transaction() as db:
        assert (
            db.execute(
                "SELECT id FROM notification_log WHERE related_type=%s AND related_id=%s",
                (LEAVE, item),
            )
            == 2
        )


def test_unmigrated_leave_blocks_before_audit(monkeypatch):
    db = Mock()
    db.fetchone.return_value = {
        "Type": "enum('pending','approved','rejected','cancelled')"
    }
    monkeypatch.setattr(business, "load", Mock(return_value={"status": "approved"}))
    check = Mock()
    notice = Mock()
    monkeypatch.setattr(business, "audit", check)
    monkeypatch.setattr(business, "inform", notice)
    with pytest.raises(business.HTTPException, match="尚未开通销假") as error:
        business.leave_end(db, {"role_code": "student"}, 12, Mock(version=2), False)
    assert error.value.status_code == 409
    check.assert_not_called()
    notice.assert_not_called()


def test_chat_cancel_reason_survives_preview(client, headers):
    student = headers("student")
    item = client.post(PATH, headers=student, json=FORM).json()["data"]["id"]
    endpoint = "/api/junqin/internal/dify/execute"
    draft = client.post(
        endpoint,
        headers=student,
        json={
            "query": f"撤销请假单{item}，取消事由是交通卡已找回",
            "action": "leave_cancel",
            "params": {"id": item},
        },
    ).json()["data"]
    assert "交通卡已找回" in draft["answer"]
    assert client.post(
        endpoint, headers=student, json={"action": "confirm", "query": "确认"}
    ).is_success
    row = client.get(f"{PATH}/{item}", headers=student).json()["data"]
    assert row["cancel_reason"] == "交通卡已找回"
