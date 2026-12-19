"""多场景稳定性回归：每类场景代表问题的路由、兜底与转人工行为。

覆盖日常问答、FAQ、投诉、转人工、闲聊、无关问题兜底、活动列表、政策与公司信息。
说明：测试环境用 hash 向量，只断言路由与行为，不断言检索排序（检索质量需真实 BGE 验收）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from backend.lvqing_service.models import EventLecture
from conftest import seed_business_data

FAQ_INGEST_KEYS = [
    "dify/lvqing/M2-04_faq_activity_and_hours.txt",
    "docs/公司信息/企业信息.docx",
]


def _ingest(client):
    r = client.post(
        "/api/lvqing/knowledge/ingest",
        json={"keys": FAQ_INGEST_KEYS, "version": "v1", "effective_date": "2026-12-19"},
    )
    body = r.json()
    assert body["code"] == 0
    assert body["data"]["ingested_chunks"] > 0


def _say(client, sid, message):
    r = client.post("/api/lvqing/chat/message", json={"session_id": sid, "message": message})
    body = r.json()
    assert body["code"] == 0
    return body["data"]


def test_scenario_faq_work_hours_not_misrouted_to_human(client):
    """客服工作时间属于 FAQ，不应被判为转人工，且能答出 9:00-18:00。"""
    _ingest(client)
    for i, msg in enumerate(["客服工作时间是几点？", "人工客服的工作时间是什么时候？"]):
        data = _say(client, f"sc-hours-{i}", msg)
        assert "faq" in data["intent_codes"], (msg, data["intent_codes"])
        assert "human_agent" not in data["intent_codes"], (msg, data["intent_codes"])
        assert data["handoff"] is None
        assert "9:00-18:00" in data["reply"], (msg, data["reply"])


def test_scenario_handoff_and_complaint(client):
    """明确要求转人工、投诉都应生成工单并交人工。"""
    human = _say(client, "sc-human", "我要转人工")
    assert "human_agent" in human["intent_codes"]
    assert human["handoff"]

    complaint = _say(client, "sc-complaint", "我要投诉你们的服务")
    assert "complaint" in complaint["intent_codes"]
    assert complaint["handoff"]


def test_scenario_casual_chat(client):
    data = _say(client, "sc-casual", "你好呀今天心情不错")
    assert "casual_chat" in data["intent_codes"]
    assert data["handoff"] is None
    assert data["reply"]


def test_scenario_unknown_question_falls_back_to_menu(client):
    """无关问题不胡乱回答，给菜单式兜底引导。"""
    for i, msg in enumerate(["帮我写一首关于宇宙的古诗", "帮我预测一下下届世界杯冠军"]):
        data = _say(client, f"sc-unknown-{i}", msg)
        assert data["clarify"] is True
        assert "没太理解" in data["reply"], (msg, data["reply"])
        assert data["handoff"] is None


def test_scenario_company_info_and_policy(client):
    _ingest(client)
    company = _say(client, "sc-company", "公司的地址在哪里？")
    assert "company_inquiry" in company["intent_codes"]
    assert company["citations"]

    policy = _say(client, "sc-policy", "新加坡本科申请条件是什么")
    assert "policy_query" in policy["intent_codes"]
    assert policy["reply"]


def test_scenario_event_list_shows_choices(client, app):
    """有多个活动时先列清单让用户选择，而不是直接替用户报名。"""
    seed_business_data(app)
    db = app.state.database.session()
    try:
        db.add(
            EventLecture(
                event_name="德国硕士申请线下讲座",
                event_type="offline",
                description="德国硕士申请与签证说明。",
                start_time=datetime.now() + timedelta(days=10),
                end_time=datetime.now() + timedelta(days=10, hours=1),
                location="广州校区",
                max_participants=30,
                current_participants=0,
                status="upcoming",
            )
        )
        db.commit()
    finally:
        db.close()

    data = _say(client, "sc-event-list", "最近有什么活动可以参加？")
    assert "event_register" in data["intent_codes"]
    assert "请告诉我您想参加哪一场" in data["reply"]
    assert "新加坡留学政策线上说明会" in data["reply"]
    assert "德国硕士申请线下讲座" in data["reply"]
