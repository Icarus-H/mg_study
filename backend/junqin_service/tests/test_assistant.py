from app.clients.dify import strip_think
from app.core.auth import CAPABILITIES
from app.services import assistant

CHAT = "/api/junqin/dify/chat"
EXECUTE = "/api/junqin/internal/dify/execute"


def chat(client, session, query):
    response = client.post(CHAT, headers=session, json={"query": query})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_strip_think():
    assert (
        strip_think("\n<ThInK>甲\n乙</think>\n\n正文<think>丙</THINK>。\n") == "正文。"
    )
    assert strip_think(" \n<THINK>\n中文答复") == "中文答复"
    assert strip_think("说明 <think> 标记的用途") == "说明 <think> 标记的用途"
    assert strip_think("<think>只有推理</think>") == ""


def test_dify_answer(client, headers, monkeypatch):
    response = {
        "answer": "<think>草稿</think>\n联系 13812340001",
        "conversation_id": "c1",
    }
    monkeypatch.setattr(assistant, "invoke", lambda *args: response)
    student = headers("student")
    reply = chat(client, student, "你好")
    assert reply["source"] == "dify" and reply["conversation_id"] == "c1"
    assert reply["answer"] == "联系 138****0001"
    response["answer"] = "<think>草稿</think>"
    assert chat(client, student, "你好")["source"] == "local_rule"


def test_resume_by_session(client, headers):
    student = headers("student")
    start = chat(client, student, "我的请假、工单和成绩")
    assert start["followups"] == ["工单", "成绩"]
    assert "回复「继续」即可办理下一项：工单" in start["answer"]
    assert "暂无待继续" in chat(client, headers("student"), "继续")["answer"]
    second = chat(client, student, "继续")
    assert second["followups"] == ["成绩"]
    assert second["answer"].startswith(
        chat(client, headers("student"), "我的工单")["answer"]
    )
    assert chat(client, student, "继续") == chat(client, student, "我的成绩")
    assert "暂无待继续" in chat(client, student, "继续")["answer"]


def test_capabilities_rechecked(client, headers, monkeypatch):
    employee = headers("employee")
    reply = chat(client, employee, "请假、成绩和投诉")
    assert reply["followups"] == []
    assert reply == chat(client, employee, "我的工单")
    assert "成绩" not in chat(client, employee, "我的成绩")["answer"]
    student = headers("student")
    chat(client, student, "请假、成绩、工单")
    monkeypatch.setitem(CAPABILITIES, "student", ["feedback.view", "assistant.chat"])
    assert chat(client, student, "继续") == chat(client, student, "我的工单")
    for action in ("score_list", "feedback_create"):
        response = client.post(
            EXECUTE, headers=student, json={"action": action, "query": "查询"}
        )
        assert response.status_code == 403
    monkeypatch.setitem(CAPABILITIES, "student", ["feedback.view"])
    assert client.post(CHAT, headers=student, json={"query": "工单"}).status_code == 403


def test_cancel_and_confirm_permissions(client, headers, monkeypatch):
    student = headers("student")
    draft = {
        "action": "feedback_create",
        "params": {"content": "接机时间"},
        "query": "咨询接机",
    }
    assert client.post(EXECUTE, headers=student, json=draft).status_code == 200
    with monkeypatch.context() as patch:
        patch.setitem(CAPABILITIES, "student", ["assistant.chat"])
        assert (
            client.post(CHAT, headers=student, json={"query": "确认"}).status_code
            == 403
        )
    reply = chat(client, student, "取消")
    assert reply["source"] == "local_rule"
    assert reply["answer"] == "已取消本次操作。"
    assert client.post(CHAT, headers=student, json={"query": "确认"}).status_code == 409
    chat(client, student, "我的工单和成绩")
    chat(client, student, "取消")
    assert "暂无待继续" in chat(client, student, "继续")["answer"]


def test_cancel_leaves_form_preview_intact(client, headers):
    teacher = headers("team_leader")
    path = "/api/junqin/leave/requests"
    leave = client.post(
        path,
        headers=headers("student"),
        json={
            "leave_type": "sick",
            "start_time": "2027-03-01T10:00",
            "end_time": "2027-03-01T15:00",
            "reason": "复查",
        },
    ).json()["data"]
    path += f"/{leave['id']}"
    approval = {"status": "approved", "version": 1}
    approval["preview_token"] = client.post(
        path + "/preview", headers=teacher, json=approval
    ).json()["data"]["preview_token"]
    chat(client, teacher, "取消")
    assert (
        client.post(path + "/approve", headers=teacher, json=approval).status_code
        == 200
    )
    assert "复查" not in chat(client, teacher, "待审请假")["answer"]
    assert "复查" in chat(client, teacher, "请假")["answer"]


def test_dify_collecting_uses_current_missing_field(client, headers, monkeypatch):
    generic = "请再说明要办理的事项和具体要求。"
    remote = {"answer": generic, "conversation_id": "example"}
    monkeypatch.setattr(assistant, "invoke", lambda *args: remote)
    student = headers("student")
    pending = None
    for query, expected in [
        ("我要请假", "病假、事假还是紧急请假"),
        ("病假", "开始时间"),
        ("2027-08-10 09:00", "结束时间"),
        ("2027-08-10 15:00", "事由"),
    ]:
        body = {"query": query, "pending_action": pending}
        reply = client.post(
            "/api/junqin/portal/chat", headers=student, json=body
        ).json()["data"]
        pending = reply["pending_action"]
        assert reply["source"] == "dify" and reply["conversation_id"] == "example"
        assert pending["stage"] == "collecting" and expected in pending["summary"]
        assert (
            reply["answer"].startswith(pending["summary"])
            and generic not in reply["answer"]
        )
    assert "补齐" in chat(client, student, "确认")["answer"]
    assert (
        chat(client, student, "复查")["pending_action"]["stage"] == "awaiting_confirm"
    )
    assert "取消" in chat(client, student, "取消")["answer"]
    assert "描述" in chat(client, student, "我要反馈")["answer"]
    teacher = headers("team_leader")
    assert "单号" in chat(client, teacher, "驳回请假")["answer"]
    assert "驳回意见" in chat(client, teacher, "#6")["answer"]


def test_dify_callback_card_and_confirm(client, headers, monkeypatch):
    teacher = headers("team_leader")
    student = headers("student")
    leave = chat(client, student, "请病假 2027-08-10 09:00 到 2027-08-10 15:00 复查")
    assert leave["pending_action"]["stage"] == "awaiting_confirm"
    item_id = int(
        chat(client, student, "确认提交")["answer"].split("#")[1].split("。")[0]
    )

    def invoke(*args):
        body = {
            "action": "leave_preview",
            "query": "同意请假",
            "params": {"id": item_id, "status": "approved"},
        }
        result = client.post(EXECUTE, headers=teacher, json=body).json()["data"]
        return {**result, "conversation_id": "example"}

    monkeypatch.setattr(assistant, "invoke", invoke)
    reply = chat(client, teacher, f"同意请假 #{item_id}")
    pending = reply["pending_action"]
    assert pending["fields"]["编号"] == item_id and reply["source"] == "dify"
    assert pending["stage"] == "awaiting_confirm"
    confirm = {"query": "确认执行", "pending_action": pending}
    assert (
        "已确认"
        in client.post(CHAT, headers=teacher, json=confirm).json()["data"]["answer"]
    )
    assert client.post(CHAT, headers=teacher, json=confirm).status_code == 409
