"""转人工工单与线索沉淀测试。"""
from __future__ import annotations

from datetime import datetime

from backend.lvqing_service.utils import SHANGHAI_TZ


def test_handoff_online_hours_and_next_opening(app):
    handoff = app.state.handoff
    monday_morning = datetime(2026, 12, 21, 10, 0, tzinfo=SHANGHAI_TZ)
    friday_evening = datetime(2026, 12, 25, 19, 0, tzinfo=SHANGHAI_TZ)
    assert handoff.is_online(monday_morning) is True
    assert handoff.is_online(friday_evening) is False
    assert handoff.next_online_time(friday_evening) == "12月28日（周一）09:00"

def test_handoff_status_ticket_contact_ack(client):
    r = client.get("/api/lvqing/handoff/status")
    data = r.json()["data"]
    assert "is_online" in data
    assert "hours" in data

    r = client.post(
        "/api/lvqing/handoff/tickets",
        json={
            "session_id": "h-1",
            "summary": "咨询新加坡本科",
            "intent": "course_recommend",
            "slots": {"country": "新加坡", "education": "高中"},
        },
    )
    ticket = r.json()["data"]
    ticket_id = ticket["ticket_id"]
    assert ticket_id
    assert ticket["ticket"]["status"] in ("open", "waiting")

    r = client.get("/api/lvqing/handoff/tickets")
    tickets = r.json()["data"]["tickets"]
    assert any(t["ticket_id"] == ticket_id for t in tickets)

    r = client.post(
        f"/api/lvqing/handoff/tickets/{ticket_id}/contact",
        json={"contact": "13812345678", "name": "张三"},
    )
    data = r.json()["data"]
    assert data["lead"] is not None
    assert data["lead_id"]
    assert "13812345678" not in str(r.json())

    r = client.post(f"/api/lvqing/handoff/tickets/{ticket_id}/ack")
    assert r.json()["data"]["status"] == "processing"


def test_handoff_ticket_not_found(client):
    r = client.post("/api/lvqing/handoff/tickets/not-exist/ack")
    assert r.status_code == 404
    r = client.post(
        "/api/lvqing/handoff/tickets/not-exist/contact",
        json={"contact": "13812345678"},
    )
    assert r.status_code == 404
