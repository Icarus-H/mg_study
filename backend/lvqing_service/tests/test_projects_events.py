"""项目查询/推荐、活动报名测试。"""
from __future__ import annotations

from backend.lvqing_service.models import CourseProject, EventLecture
from conftest import seed_business_data


def test_projects_list_and_recommend(client, app):
    seed_business_data(app)
    r = client.get("/api/lvqing/projects")
    projects = r.json()["data"]["projects"]
    assert len(projects) == 2

    r = client.get("/api/lvqing/projects", params={"keyword": "新加坡"})
    assert len(r.json()["data"]["projects"]) == 1
    assert "新加坡" in r.json()["data"]["projects"][0]["project_name"]

    r = client.post(
        "/api/lvqing/recommend",
        json={"education": "高中", "country": "新加坡", "budget_max": 100000},
    )
    data = r.json()["data"]
    assert data["recommendations"]
    assert data["slots"]["country"] == "新加坡"
    first = data["recommendations"][0]
    assert "新加坡" in first["project_name"]


def test_recommend_missing_slots(client, app):
    seed_business_data(app)
    r = client.post("/api/lvqing/recommend", json={})
    assert r.json()["code"] == 0
    data = r.json()["data"]
    # 缺教育/国家时应给出澄清而非崩溃
    assert "clarify" in data or "missing_slots" in data or data["recommendations"] is not None


def test_project_not_found(client):
    r = client.get("/api/lvqing/projects/99999")
    assert r.status_code == 404
    assert r.json()["code"] == 4041


def test_inactive_project_is_hidden_from_detail(client, app):
    seed_business_data(app)
    db = app.state.database.session()
    try:
        project = db.query(CourseProject).first()
        project.status = 0
        project_id = project.id
        db.commit()
    finally:
        db.close()

    response = client.get(f"/api/lvqing/projects/{project_id}")
    assert response.status_code == 404
    assert response.json()["code"] == 4041


def test_events_list_register_cancel_and_mask(client, app):
    seed_business_data(app)
    r = client.get("/api/lvqing/events")
    events = r.json()["data"]["events"]
    assert len(events) == 1
    event_id = events[0]["id"]

    r = client.post(
        f"/api/lvqing/events/{event_id}/register",
        json={"customer_name": "张三", "contact_info": "13812345678"},
    )
    body = r.json()
    assert body["code"] == 0
    reg = body["data"]
    assert reg["status"] == "registered"
    reg_id = reg["registration"]["id"]
    assert "13812345678" not in str(reg)
    assert reg["event"]["current_participants"] == 1

    # 重复报名被拒绝
    r = client.post(
        f"/api/lvqing/events/{event_id}/register",
        json={"customer_name": "张三", "contact_info": "13812345678"},
    )
    assert r.status_code == 409
    assert r.json()["code"] != 0

    # 我的报名（脱敏）
    r = client.get("/api/lvqing/registrations", params={"contact_info": "13812345678"})
    rows = r.json()["data"]["registrations"]
    assert len(rows) == 1

    # 取消
    r = client.post(
        f"/api/lvqing/events/registrations/{reg_id}/cancel",
        json={"contact_info": "13812345678"},
    )
    assert r.json()["code"] == 0
    assert r.json()["data"]["registration"]["status"] == "cancelled"


def test_full_event_waitlist_is_promoted_after_cancellation(client, app):
    seed_business_data(app)
    db = app.state.database.session()
    try:
        event = db.query(EventLecture).first()
        event.max_participants = 1
        db.commit()
        event_id = event.id
    finally:
        db.close()

    first = client.post(
        f"/api/lvqing/events/{event_id}/register",
        json={"customer_name": "张三", "contact_info": "13812345678"},
    ).json()["data"]
    second = client.post(
        f"/api/lvqing/events/{event_id}/register",
        json={"customer_name": "李四", "contact_info": "13912345678"},
    ).json()["data"]
    assert first["status"] == "registered"
    assert second["status"] == "waitlisted"
    assert second["waitlist_position"] == 1

    cancelled = client.post(
        f"/api/lvqing/events/registrations/{first['registration']['id']}/cancel",
        json={"contact_info": "13812345678"},
    ).json()["data"]
    assert cancelled["promoted"]["customer_name"] == "李四"
    assert cancelled["promoted"]["status"] == "registered"
    assert cancelled["event"]["current_participants"] == 1


def test_event_register_validation(client, app):
    seed_business_data(app)
    r = client.post(
        "/api/lvqing/events/1/register",
        json={"customer_name": "A", "contact_info": "123"},
    )
    assert r.status_code == 400
    assert r.json()["code"] != 0

    r = client.post(
        "/api/lvqing/events/99999/register",
        json={"customer_name": "张三", "contact_info": "13812345678"},
    )
    assert r.status_code == 404
    assert r.json()["code"] == 4040
