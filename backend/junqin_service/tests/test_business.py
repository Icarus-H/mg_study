import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest

from app.core.config import settings
from app.core.db import transaction
from app.repositories.clean import clean

API = "/api/junqin"
LEAVE = API + "/leave/requests"
TICKET = API + "/feedback/tickets"
SCORE = API + "/scores"
COMMAND = API + "/internal/dify/execute"
FORM = {
    "leave_type": "sick",
    "start_time": "2027-01-04T09:00",
    "end_time": "2027-01-04T12:00",
    "reason": "复诊",
}


def ok(res):
    assert res.status_code == 200, res.text
    envelope = res.json()
    assert envelope["code"] == 0 and envelope["message"] == "ok"
    return envelope["data"]


def test_auth(client, headers, monkeypatch):
    missing = client.get(LEAVE)
    assert missing.status_code == 401 and missing.json()["code"] == 4003
    phone = "13800000001"
    ok(client.post(API + "/auth/sms/send", json={"phone": phone}))
    body = {"phone": phone, "code": settings.sms_test_code}
    profile = ok(client.post(API + "/auth/login", json=body))
    assert profile["phone"] == "138****0001" and "password_hash" not in profile
    assert client.post(API + "/auth/login", json=body).status_code == 401
    login = {"username": "teacher_lin", "password": settings.demo_password}
    assert (
        ok(client.post(API + "/auth/login", json=login))["role_code"] == "team_leader"
    )
    assert (
        client.post(
            API + "/auth/login", json={**login, "password": "invalid"}
        ).status_code
        == 401
    )
    verify = API + "/internal/dify/verify-session"
    token = {"session_token": profile["session_token"]}
    assert ok(client.post(verify, json=token))["valid"]
    assert not ok(client.post(verify, json={"session_token": "invalid"}))["valid"]
    with transaction() as db:
        db.execute(
            "UPDATE sys_auth_session SET revoked=1 WHERE user_id=%s",
            (profile["user_id"],),
        )
    assert not ok(client.post(verify, json=token))["valid"]
    monkeypatch.setattr(settings, "demo_enabled", False)
    assert (
        client.post(API + "/demo/switch-role", json={"role_code": "admin"}).status_code
        == 403
    )


def test_isolation(client, headers):
    other = headers("other")
    leave = ok(client.post(LEAVE, headers=other, json=FORM))
    for role in ["student", "team_leader", "manager"]:
        h = headers(role)
        assert leave["id"] not in [
            row["id"] for row in ok(client.get(LEAVE, headers=h))
        ]
        assert client.get(f"{LEAVE}/{leave['id']}", headers=h).status_code == 404
    assert (
        client.get(f"{LEAVE}/{leave['id']}", headers=headers("admin")).status_code
        == 200
    )
    assert client.get(LEAVE, headers=headers("employee")).status_code == 403
    assert client.get(SCORE, headers=headers("employee")).status_code == 403
    student = headers("student")
    assigned = ok(client.post(TICKET, headers=student, json={"content": "接机安排"}))
    emp = headers("employee")
    path = f"{TICKET}/{assigned['id']}"
    assert client.get(path, headers=emp).status_code == 404
    with transaction() as db:
        db.execute(
            """UPDATE student_feedback_ticket SET assignee_id=(SELECT id FROM sys_user
                   WHERE username='sales_chen') WHERE id=%s""",
            (assigned["id"],),
        )
    take = {"version": 1, "status": "processing"}
    manager = headers("manager")
    # 基线张经理与林班主任不同部门，临时将该部门交给张经理验证升级处理。
    assert client.get(path, headers=manager).status_code == 404
    with transaction() as db:
        db.execute("UPDATE sys_organization SET manager_id=2 WHERE id=3")
    assert client.patch(path, json=take, headers=manager).status_code == 403
    assert ok(client.patch(path, json=take, headers=emp))["status"] == "processing"
    assert client.get(path, headers=other).status_code == 404
    assert client.get(path, headers=headers("teacher2")).status_code == 404
    assert client.get(path, headers=manager).status_code == 200
    with transaction() as db:
        db.execute("UPDATE sys_organization SET manager_id=3 WHERE id=3")


def test_leave_lifecycle_and_concurrency(client, headers):
    s, t = headers("student"), headers("team_leader")
    assert (
        client.post(
            LEAVE, json={**FORM, "start_time": FORM["end_time"]}, headers=s
        ).status_code
        == 422
    )
    assert client.post(LEAVE, json=FORM, headers=t).status_code == 403
    body = {**FORM, "idempotency_key": "same-submit"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(lambda _: ok(client.post(LEAVE, json=body, headers=s)), range(2))
        )
    assert results[0]["id"] == results[1]["id"]
    path = f"{LEAVE}/{results[0]['id']}"
    assert (
        client.post(path + "/return", headers=s, json={"version": 1}).status_code == 409
    )
    approve = {"status": "approved", "version": 1}
    assert client.post(path + "/approve", headers=s, json=approve).status_code == 403
    assert client.post(path + "/approve", headers=t, json=approve).status_code == 409
    assert (
        client.post(
            path + "/preview", headers=t, json={"version": 1, "status": "rejected"}
        ).status_code
        == 422
    )
    approve["preview_token"] = ok(
        client.post(path + "/preview", headers=t, json=approve)
    )["preview_token"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda _: client.post(path + "/approve", headers=t, json=approve),
                range(2),
            )
        )
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert ok(client.post(path + "/return", headers=s, json={"version": 2}))[
        "return_time"
    ]
    second = ok(client.post(LEAVE, json=FORM, headers=s))
    assert (
        ok(
            client.post(
                f"{LEAVE}/{second['id']}/cancel", headers=s, json={"version": 1}
            )
        )["status"]
        == "cancelled"
    )
    notices = ok(client.get(API + "/notifications", headers=s))
    assert any(n["target_url"] == "/portal/#student/leave" for n in notices)
    with transaction() as db:
        db.execute(
            "SELECT connector_code FROM integration_sync_log WHERE biz_type='student_admin_service' AND biz_id=%s",
            (results[0]["id"],),
        )
        assert {r["connector_code"] for r in db.fetchall()} == {"oa", "academic"}


def test_leave_filters(client, headers):
    student = headers("student")
    body = {**FORM, "end_time": "2027-01-06T12:00", "leave_type": "emergency"}
    item = ok(client.post(LEAVE, headers=student, json=body))
    filters = {
        "start_date": "2027-01-05",
        "end_date": "2027-01-05",
        "leave_type": "emergency",
        "status": "pending",
        "student_id": 1,
    }
    assert ok(client.get(LEAVE, headers=student, params=filters)) == [item]
    assert ok(client.get(LEAVE, headers=headers("other"), params=filters)) == []
    invalid = client.get(
        LEAVE, headers=student, params={**filters, "end_date": "2027-01-04"}
    )
    assert invalid.status_code == 422 and invalid.json()["code"] == 4001


def test_dialog_confirmation(client, headers):
    s, t = headers("student"), headers("team_leader")
    item = ok(client.post(LEAVE, headers=s, json=FORM))
    preview = {
        "action": "leave_preview",
        "params": {"id": item["id"], "status": "approved"},
        "query": "同意请假",
    }
    assert client.post(COMMAND, json=preview, headers=s).status_code == 403
    assert "确认" in ok(client.post(COMMAND, json=preview, headers=t))["answer"]
    confirm = {"action": "confirm", "query": "确认"}
    assert (
        client.post(COMMAND, json={**confirm, "query": "未确认"}, headers=t).status_code
        == 422
    )
    assert (
        client.post(COMMAND, json=confirm, headers=headers("team_leader")).status_code
        == 409
    )
    assert "已确认" in ok(client.post(COMMAND, json=confirm, headers=t))["answer"]
    assert client.post(COMMAND, json=confirm, headers=t).status_code == 409
    reply = ok(client.post(API + "/dify/chat", headers=s, json={"query": "我的请假"}))
    assert reply["source"] == "local_rule" and "改分" not in reply["answer"]


def test_chat_draft_and_followups(client, headers):
    student = headers("student")
    data = {
        "action": "feedback_create",
        "params": {"content": "宿舍建议 13900000001", "ticket_type": "suggestion"},
        "query": "提交住宿建议",
    }
    before = ok(client.get(TICKET, headers=student))
    reply = ok(client.post(COMMAND, json=data, headers=student))
    assert "确认" in reply["answer"] and "13900000001" not in reply["answer"]
    assert ok(client.get(TICKET, headers=student)) == before
    confirm = {"action": "confirm", "query": "确认"}
    ok(client.post(COMMAND, json=confirm, headers=student))
    assert client.post(COMMAND, json=confirm, headers=student).status_code == 409
    after = ok(client.get(TICKET, headers=student))
    assert len(after) == len(before) + 1 and after[0]["ticket_type"] == "suggestion"
    reply = ok(
        client.post(
            API + "/dify/chat", headers=student, json={"query": "我的工单、请假和成绩"}
        )
    )
    assert "宿舍建议" in reply["answer"] and reply["followups"] == ["请假", "成绩"]


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("签证回执", "签证办理"),
        ("院校材料", "院校申请"),
        ("租房问题", "生活服务"),
        ("咨询收费", "其他"),
    ],
)
def test_summary_fallback(client, headers, text, category, monkeypatch):
    monkeypatch.setattr(settings, "dify_summary_api_key", secrets.token_hex(12))
    call = Mock(side_effect=httpx.ReadTimeout("timeout"))
    monkeypatch.setattr(httpx, "post", call)
    response = ok(
        client.post(TICKET, headers=headers("student"), json={"content": text})
    )
    assert call.call_args.args[0].endswith("/v1/workflows/run")
    assert (
        response["category"] == category and response["summary_source"] == "local_rule"
    )


def test_ticket(client, headers, monkeypatch):
    s, t = headers("student"), headers("team_leader")
    monkeypatch.setattr(settings, "dify_summary_api_key", secrets.token_hex(12))
    response = httpx.Response(
        200,
        request=httpx.Request("POST", "https://example.invalid"),
        json={
            "data": {
                "status": "succeeded",
                "outputs": {"summary": "材料补交", "category": "院校申请"},
            }
        },
    )
    post = Mock(return_value=response)
    monkeypatch.setattr(httpx, "post", post)
    ticket = ok(
        client.post(
            TICKET, json={"content": "申请材料如何补交？电话 13800000001"}, headers=s
        )
    )
    assert ticket["summary_source"] == "dify" and ticket["content"] == "材料补交"
    assert "13800000001" not in post.call_args.kwargs["json"]["inputs"]["content"]
    with transaction() as db:
        db.execute(
            """SELECT payload_snapshot FROM ai_audit_log
            WHERE target_table='student_feedback_ticket' AND target_id=%s
            AND payload_snapshot->>'$.action'='create'""",
            (ticket["id"],),
        )
        snapshot = db.fetchone()["payload_snapshot"]
        assert "材料补交" in snapshot and "13800000001" not in snapshot
    path = f"{TICKET}/{ticket['id']}"
    assert (
        client.patch(
            path, json={"status": "resolved", "version": 1}, headers=t
        ).status_code
        == 409
    )
    extra = {
        "content": "证明文件",
        "attachment_urls": ["https://example.org/doc"],
        "version": 1,
    }
    assert (
        ok(client.post(path + "/supplement", json=extra, headers=s))["attachment_urls"]
        == extra["attachment_urls"]
    )
    ok(client.patch(path, json={"status": "processing", "version": 2}, headers=t))
    assert (
        client.patch(
            path, json={"status": "resolved", "version": 3}, headers=t
        ).status_code
        == 422
    )
    row = ok(
        client.patch(
            path,
            json={"status": "resolved", "version": 3, "solution": "已收到"},
            headers=t,
        )
    )
    assert row["is_notified"] and row["resolved_time"]
    ok(client.patch(path, json={"status": "closed", "version": 4}, headers=t))
    assert (
        client.post(
            path + "/rate", json={"satisfaction": 6, "version": 5}, headers=s
        ).status_code
        == 422
    )
    assert (
        ok(
            client.post(
                path + "/rate", json={"satisfaction": 5, "version": 5}, headers=s
            )
        )["satisfaction"]
        == 5
    )
    assert (
        client.post(
            path + "/rate", json={"satisfaction": 1, "version": 6}, headers=s
        ).status_code
        == 409
    )


def test_scores(client, headers):
    s, t = headers("student"), headers("team_leader")
    sid = ok(client.get(API + "/auth/me", headers=s))["student_id"]
    body = {"student_id": sid, "course_name": "法语", "semester": "2026-1", "score": 89}
    for role in ("employee", "manager", "student"):
        assert client.post(SCORE, headers=headers(role), json=body).status_code == 403
    assert client.post(SCORE, headers=headers("teacher2"), json=body).status_code == 404
    row = ok(client.post(SCORE, headers=t, json=body))
    path = f"{SCORE}/{row['id']}"
    assert client.post(SCORE, headers=t, json=body).status_code == 409
    edit = {"version": 1, "score": 96.5, "remark": "复核卷面"}
    assert client.put(path, headers=t, json=edit).status_code == 409
    assert (
        client.post(
            path + "/preview", headers=t, json={**edit, "score": 101}
        ).status_code
        == 422
    )
    edit["preview_token"] = ok(client.post(path + "/preview", headers=t, json=edit))[
        "preview_token"
    ]
    confirm = {"action": "confirm", "query": "确认"}
    assert client.post(COMMAND, headers=t, json=confirm).status_code == 409
    assert client.put(path, headers=t, json={**edit, "score": 98}).status_code == 409
    assert client.put(path, headers=headers("admin"), json=edit).status_code == 409
    assert ok(client.put(path, headers=t, json=edit))["score"] == 96.5
    assert client.put(path, headers=t, json=edit).status_code == 409
    assert client.get(path, headers=headers("other")).status_code == 404
    rejected = client.post(LEAVE, headers=s, json={**FORM, "reason": "绕过审计"})
    assert rejected.status_code == 403 and rejected.json()["code"] == 4003
    with transaction() as db:
        db.execute(
            """SELECT audit_status, payload_snapshot->>'$.confirmed_by_human' AS confirmed
            FROM ai_audit_log WHERE target_table='student_score' AND target_id=%s
            AND payload_snapshot->>'$.action'='correct'""",
            (row["id"],),
        )
        assert list(db.fetchall()) == [{"audit_status": "approved", "confirmed": "1"}]
        db.execute(
            "SELECT COUNT(*) AS n FROM ai_audit_log WHERE audit_status='rejected' AND audit_reason LIKE '%高风险%'"
        )
        assert db.fetchone()["n"] >= 1


def test_ex02():
    assert clean(
        {
            "password_hash": "x",
            "phone": "13800000001",
            "contact_info": "test@example.org",
            "score": 101,
            "status": "unknown",
            "create_time": "0000-00-00",
            "nested": [
                {
                    "PHONE": 13900000001,
                    "negative_tags": ["敏感"],
                    "dimension_scores": [2],
                }
            ],
            "attachment_url": "javascript:void(0)",
        }
    ) == {
        "phone": "138****0001",
        "contact_info": "***@***",
        "score": None,
        "status": None,
        "create_time": None,
        "nested": [{"PHONE": "139****0001"}],
        "attachment_url": None,
    }


def test_inbox_checks_student_ownership(client, headers):
    student = headers("student")
    with transaction() as db:
        db.execute("""INSERT INTO notification_log
            (user_id,notification_type,related_type,related_id,title,content)
            VALUES (5,'leave_result','student_admin_service',1,'本人记录','通知'),
                   (5,'leave_result','student_admin_service',2,'其他学生记录','通知')""")
    titles = {
        row["title"] for row in ok(client.get(API + "/notifications", headers=student))
    }
    assert "本人记录" in titles and "其他学生记录" not in titles


@pytest.mark.parametrize("role", ["student", "employee", "admin"])
def test_inbox_psych_alerts_hidden_only_from_students(client, headers, role):
    identity = headers(role)
    uid = ok(client.get(API + "/auth/me", headers=identity))["user_id"]
    rows = [
        (uid, "psych_alert", None, "敏感类型"),
        (uid, "custom", "student_psych_alert", "敏感关联"),
        (uid, "custom", None, "公开事项"),
    ]
    with transaction() as db:
        db.executemany(
            """INSERT INTO todo_item (assignee_id,todo_type,related_type,title)
               VALUES (%s,%s,%s,%s)""",
            rows,
        )
        db.executemany(
            """INSERT INTO notification_log (user_id,notification_type,related_type,title,content)
               VALUES (%s,%s,%s,%s,'通知')""",
            rows,
        )
    for path in ("/todos", "/notifications"):
        items = ok(client.get(API + path, headers=identity))
        titles = {item["title"] for item in items}
        assert "公开事项" in titles
        if role == "student":
            assert "psych_alert" not in str(items)
            assert titles.isdisjoint({"敏感类型", "敏感关联"})
        else:
            assert {"敏感类型", "敏感关联"} <= titles
