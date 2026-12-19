from app.core.db import transaction

API = "/api/junqin"
SCAN = API + "/scheduler/scan"


def test_cooldown_escalation_and_todo(client, headers):
    s, t, a, m = map(headers, ("student", "team_leader", "admin", "manager"))
    assert client.post(SCAN, headers=t).status_code == 403

    def scan():
        return client.post(SCAN, headers=a).json()["data"]

    baseline = {
        row["id"] for row in client.get(API + "/todos", headers=t).json()["data"]
    }

    def todos(who):
        return [
            x
            for x in client.get(API + "/todos", headers=who).json()["data"]
            if x["id"] not in baseline
        ]

    assert scan() == {"leave_approval": 1, "complaint_follow": 1}
    assert scan() == {"leave_approval": 0, "complaint_follow": 0}
    tasks = {x["todo_type"]: x for x in todos(t)}
    assert len(todos(t)) == 2 and not todos(s)
    leave, ticket = tasks["leave_approval"], tasks["complaint_follow"]
    assert leave["status"] == ticket["status"] == "pending"
    assert {"leave_approval", "complaint_follow"}.issubset(
        {
            x["notification_type"]
            for x in client.get(API + "/notifications", headers=t).json()["data"]
        }
    )
    with transaction() as db:
        db.execute(
            "UPDATE student_admin_service SET timeout_reminded_at=NOW()-INTERVAL 2 HOUR WHERE id=%s",
            (leave["related_id"],),
        )
        db.execute(
            "UPDATE student_feedback_ticket SET last_reminded_at=NOW()-INTERVAL 2 HOUR WHERE id=%s",
            (ticket["related_id"],),
        )
    assert scan() == {"leave_approval": 1, "complaint_follow": 1}
    assert not todos(m)  # 张经理不属于教务部门
    assert len(todos(t)) == len(todos(a)) == 1
    assert todos(t)[0]["id"] == leave["id"]
    assert todos(a)[0]["id"] == ticket["id"] and todos(a)[0]["priority"] == "urgent"
    path = f"{API}/leave/requests/{leave['related_id']}"
    approval = {"version": 1, "status": "approved"}
    draft = client.post(path + "/preview", json=approval, headers=t).json()["data"]
    approval["preview_token"] = draft["preview_token"]
    result = client.post(path + "/approve", json=approval, headers=t)
    assert result.status_code == 200 and result.json()["data"]["remind_count"] == 2
    path = f"{API}/feedback/tickets/{ticket['related_id']}"
    assert (
        client.patch(
            path, json={"version": 1, "status": "processing"}, headers=a
        ).status_code
        == 200
    )
    assert (
        client.patch(
            path,
            json={"version": 2, "status": "resolved", "solution": "已联系申请人"},
            headers=a,
        ).status_code
        == 200
    )
    assert todos(t)[0]["status"] == todos(a)[0]["status"] == "done"
    assert scan() == {"leave_approval": 0, "complaint_follow": 0}


def test_remote_scan_uses_notification_center(client, headers, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "mock_base_services", False)
    with transaction() as db:
        db.execute(
            "UPDATE student_admin_service SET timeout_reminded_at=NOW() WHERE id<>1"
        )
        db.execute("""UPDATE student_admin_service SET create_time=NOW()-INTERVAL 3 DAY
            WHERE id=1""")
        db.execute("SELECT * FROM todo_item ORDER BY id")
        tasks = db.fetchall()
    assert (
        client.post(SCAN, headers=headers("admin")).json()["data"]["leave_approval"]
        == 1
    )
    with transaction() as db:
        db.execute("SELECT * FROM todo_item ORDER BY id")
        assert tasks == db.fetchall()
        db.execute(
            "SELECT id FROM integration_sync_log WHERE biz_type='remote_notify' AND biz_id=1"
        )
        assert db.fetchone()
