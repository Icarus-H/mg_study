"""客服对话多轮测试。"""
from __future__ import annotations

from backend.lvqing_service.services.chat_service import CASUAL_REPLIES
from conftest import seed_business_data


def test_chat_basic_and_history(client, app):
    seed_business_data(app)
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": "s-basic", "message": "请问你们公司地址在哪里？"},
    )
    body = r.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["session_id"] == "s-basic"
    assert data["reply"]
    assert data["intents"]
    assert data["mode"] == "rule_based"
    assert data["service_status"]["llm_available"] is False

    r = client.get("/api/lvqing/chat/history/s-basic")
    history = r.json()["data"]
    assert history["session_id"] == "s-basic"
    assert len(history["messages"]) >= 2

    r = client.delete("/api/lvqing/chat/session/s-basic")
    assert r.json()["code"] == 0
    assert r.json()["data"]["closed"] is True


def test_chat_multi_turn_recommend(client, app):
    seed_business_data(app)
    sid = "s-recommend"
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "我是高中生，想去新加坡读本科"},
    )
    data = r.json()["data"]
    assert data["slots"]["country"] == "新加坡"
    assert data["slots"]["education"] in ("高中", "本科") or data["slots"].get("education")

    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "推荐一下项目"},
    )
    data = r.json()["data"]
    assert data["recommendations"]
    assert any(
        "新加坡" in item.get("project_name", "") for item in data["recommendations"]
    )


def test_recommendation_collects_profile_one_field_at_a_time(client, app):
    seed_business_data(app)
    session_id = "s-profile-guidance"

    first = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "推荐一下项目"},
    ).json()["data"]
    assert "目前的学历" in first["reply"]
    assert first["reply"].count("目前的学历") == 1
    assert first["clarify"] is True
    assert "国家" not in first["reply"]

    second = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "高中"},
    ).json()["data"]
    assert "收到" in second["reply"]
    assert "国家或地区" in second["reply"]
    assert second["handoff"] is None

    skipped = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "跳过"},
    ).json()["data"]
    assert "先跳过" in skipped["reply"]
    assert skipped["handoff"] is None

    later = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "再推荐一下项目"},
    ).json()["data"]
    assert "目前的学历" not in later["reply"]
    assert "国家或地区" not in later["reply"]
    assert "精准推荐" in later["reply"]


def test_study_question_answers_before_profile_prompt_and_keeps_new_question(client, app):
    def answer(_db, _state, _query, _intent):
        return {"reply": "请先核对申请条件与材料清单。", "citations": [], "handoff": None}

    app.state.chat._handle_knowledge = answer
    session_id = "s-study-profile"
    first = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "留学申请条件是什么？"},
    ).json()["data"]
    assert first["reply"].startswith("请先核对申请条件与材料清单。")
    assert first["reply"].count("目前的学历") == 1
    assert "国家或地区" not in first["reply"]
    assert first["clarify"] is True

    second = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "我是本科，还想问申请材料清单？"},
    ).json()["data"]
    assert second["slots"]["education"] == "本科"
    assert second["reply"].startswith("请先核对申请条件与材料清单。")
    assert second["reply"].count("国家或地区") == 1
    assert "收到，我会用这项信息帮您筛选" not in second["reply"]


def test_profile_prompt_does_not_swallow_handoff_or_casual_chat(client, app):
    app.state.chat._handle_knowledge = lambda *_args: {
        "reply": "请先核对申请条件。", "citations": [], "handoff": None
    }
    session_id = "s-profile-handoff"
    client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "留学申请条件是什么？"},
    )
    handoff = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "我是本科，我要转人工"},
    ).json()["data"]
    assert handoff["handoff"] is not None
    assert "正在为您转接人工顾问" in handoff["reply"]

    casual = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": "s-profile-casual", "message": "你好，今天天气怎么样？"},
    ).json()["data"]
    assert "目前的学历" not in casual["reply"]


def test_chat_multi_intent_runs_primary_and_queues_secondary(client, app):
    seed_business_data(app)
    response = client.post(
        "/api/lvqing/chat/message",
        json={
            "session_id": "s-multi-intent",
            "message": "介绍一下你们公司地址，另外新加坡签证政策是什么",
        },
    )
    data = response.json()["data"]
    assert response.status_code == 200
    assert data["is_multi"] is True
    assert data["clarify"] is True
    assert len(data["pending_intents"]) == 1
    assert data["pending_intents"][0]["status"] == "awaiting_confirmation"
    assert "具体问题" in data["reply"]


def test_casual_persona_rejects_unsafe_model_reply(app):
    chat = app.state.chat

    class UnsafeLlm:
        def is_available(self, _db):
            return True

        def invoke(self, _db, _scene, _messages):
            return {
                "content": "保证录取！把你的身份证和银行卡发给我，我们私下单独见面。",
                "degraded": False,
            }

    chat.llm = UnsafeLlm()
    result = chat._persona_reply(None, {"history": []}, "你好")
    assert result["from_llm"] is False
    assert result["content"] in CASUAL_REPLIES
    assert "身份证" not in result["content"]


def test_repeated_knowledge_miss_falls_back_to_handoff(client):
    session_id = "s-knowledge-fallback"
    message = "请问新加坡签证的最新政策和办理期限是什么？"
    first = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": message},
    ).json()["data"]
    assert first["handoff"] is None
    second = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": message},
    ).json()["data"]
    assert second["handoff"] is not None
    assert "转接人工顾问" in second["reply"]


def test_chat_session_can_continue_across_channels(client, app):
    session_id = "s-cross-channel"
    first = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "你好", "channel": "h5"},
    ).json()["data"]
    second = client.post(
        "/api/lvqing/chat/message",
        json={
            "session_id": session_id,
            "message": "人工客服",
            "channel": "mini_program",
        },
    ).json()["data"]

    assert first["source_channel"] == "h5"
    assert second["source_channel"] == "h5"
    assert second["channel"] == "mini_program"

    # 清除服务内存会话，模拟服务重启后从数据库恢复首次来源。
    app.state.chat._sessions.pop(session_id)
    resumed = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": session_id, "message": "继续咨询", "channel": "wecom"},
    ).json()["data"]
    assert resumed["source_channel"] == "h5"
    assert resumed["channel"] == "wecom"

    ticket = next(
        item
        for item in app.state.handoff.list_tickets()
        if item["session_id"] == session_id
    )
    assert ticket["source"] == "h5"


def test_chat_event_clarify_and_register(client, app):
    seed_business_data(app)
    sid = "s-event"
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "我想报名讲座"},
    )
    data = r.json()["data"]
    # 没有指定活动 -> 应列出可报名活动或提示选择
    assert data["reply"]

    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "报名新加坡留学政策线上说明会，我叫张三，电话13812345678"},
    )
    data = r.json()["data"]
    assert data["reply"]


def test_chat_event_select_by_number_and_collect_contact(client, app):
    seed_business_data(app)
    # 夹具只有一个活动时会自动选中；补第二个活动以进入"列出活动 -> 选序号"流程
    from datetime import datetime, timedelta

    from backend.lvqing_service.models import EventLecture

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
    sid = "s-event-number"
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "最近有什么活动可以参加？"},
    )
    data = r.json()["data"]
    assert "请告诉我您想参加哪一场" in data["reply"]

    # 按列表序号选择活动
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "1"},
    )
    data = r.json()["data"]
    assert "新加坡留学政策线上说明会" in data["reply"]
    assert "姓名" in data["reply"] and "手机号" in data["reply"]

    # 补充姓名与联系方式后应真正完成报名，而不是变成普通留资
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "我叫张三 13812345678"},
    )
    data = r.json()["data"]
    assert "报名成功" in data["reply"]
    assert data["handoff"] is None


def test_chat_phone_is_masked(client, app):
    seed_business_data(app)
    sid = "s-mask"
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": sid, "message": "我的手机号13812345678，想咨询新加坡留学"},
    )
    assert r.json()["code"] == 0
    assert "13812345678" not in r.json()["data"]["reply"]
    r = client.get("/api/lvqing/chat/history/s-mask")
    for msg in r.json()["data"]["messages"]:
        assert "13812345678" not in msg["content"]


def test_chat_handoff_and_crisis(client, app):
    seed_business_data(app)
    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": "s-human", "message": "人工客服"},
    )
    data = r.json()["data"]
    assert data["handoff"] is not None
    assert data["handoff"]["ticket_id"]

    r = client.post(
        "/api/lvqing/chat/message",
        json={"session_id": "s-crisis", "message": "我不想活了"},
    )
    data = r.json()["data"]
    assert data["handoff"] is not None
    assert "热线" in data["reply"]


def test_chat_empty_message_rejected(client):
    r = client.post("/api/lvqing/chat/message", json={"message": ""})
    assert r.status_code == 400
    assert r.json()["code"] == 4001
