"""官网身份转换用真实临时库，M2 出站用替身。"""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from app.clients import dify
from app.core.config import BASE, settings
from app.core.db import transaction
from app.services import assistant
from app.services import auth as auth_service

API = "/api/junqin"
REGISTER = API + "/portal/register"
ACTIVATE = API + "/portal/activate-student"
ENROLL = API + "/workbench/students/enroll"
CHAT = API + "/portal/chat"
SMS = API + "/auth/sms/send"
LOGIN = API + "/auth/login"
ME = API + "/auth/me"
M2 = "m2_customer_service"


def ok(response):
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["code"] == 0 and result["message"] == "ok"
    return result["data"]


def auth(profile):
    return {"X-Session-Token": profile["session_token"]}


def register(client, phone, **extra):
    body = {"phone": phone, "real_name": "注册示例", "password": settings.demo_password}
    return ok(client.post(REGISTER, json={**body, **extra}))


def test_prospect_registration_and_duplicates(client):
    phone = "18800007001"
    profile = register(client, phone, username="applicant")
    assert profile["role_code"] == "prospect" and profile["user_type"] == "student"
    assert profile["student_id"] is None and not profile["can_enter_student_center"]
    assert profile["phone"] == "188****7001" and "password_hash" not in profile
    assert profile["visible_menus"] == ["portal", "assistant"]
    assert profile["visible_modules"] == ["portal", "chat", "M2"]
    assert profile["capabilities"] == [
        "portal.view",
        "portal.activate_student",
        "assistant.chat",
    ]
    context = ok(
        client.post(
            API + "/auth/verify-context",
            headers=auth(profile),
            json={"required_permission": "leave.view"},
        )
    )
    assert context["valid"] and not context["authorized"]
    assert "student_no" not in context["basic_profile"]
    with transaction() as db:
        db.execute(
            "SELECT login_channel FROM sys_auth_session WHERE user_id=%s",
            (profile["user_id"],),
        )
        assert db.fetchone()["login_channel"] == "web"
        assert (
            db.execute(
                "SELECT id FROM student_info WHERE user_id=%s", (profile["user_id"],)
            )
            == 0
        )
    body = {"real_name": "另一位", "password": settings.demo_password}
    for values in (
        {"phone": phone, "username": "another"},
        {"phone": "18800007002", "username": "applicant"},
    ):
        assert client.post(REGISTER, json={**body, **values}).status_code == 409
    login = {"username": "applicant", "password": settings.demo_password}
    assert (
        ok(client.post(LOGIN, json={**login, "portal_scope": "portal"}))["user_id"]
        == profile["user_id"]
    )
    denied = client.post(LOGIN, json={**login, "portal_scope": "workbench"})
    assert denied.status_code == 403
    assert denied.json()["message"] == "非内部员工账号，请前往官网入口登录"


def test_registration_sms_scene_and_rollback(client, monkeypatch):
    phone = "18800007003"
    payload = {"phone": phone, "real_name": "短信注册"}
    sms = {"phone": phone, "scene": "register"}
    code = settings.sms_test_code
    assert client.post(REGISTER, json=payload).status_code == 422
    assert (
        client.post(
            REGISTER, json={**payload, "code": code, "password": settings.demo_password}
        ).status_code
        == 422
    )
    with monkeypatch.context() as patch:
        patch.setattr(settings, "demo_enabled", False)
        assert client.post(SMS, json=sms).status_code == 503
    assert phone not in ok(client.post(SMS, json={"phone": phone}))["message"]
    assert phone not in ok(client.post(SMS, json=sms))["message"]
    with transaction() as db:
        db.execute("SELECT scene,used FROM sys_auth_sms_code WHERE phone=%s", (phone,))
        assert db.fetchall() == [{"scene": "register", "used": 0}]
    payload["code"] = code
    wrong = str((int(code) + 1) % 1000000).zfill(6)
    assert client.post(REGISTER, json={**payload, "code": wrong}).status_code == 401
    duplicate = client.post(REGISTER, json={**payload, "username": "admin"})
    assert duplicate.status_code == 409
    result = ok(client.post(REGISTER, json=payload))
    assert result["role_code"] == "prospect"
    with transaction() as db:
        db.execute(
            "SELECT used FROM sys_auth_sms_code WHERE phone=%s AND scene='register'",
            (phone,),
        )
        assert db.fetchone()["used"] == 1
    assert client.post(LOGIN, json={"phone": phone, "code": code}).status_code == 401
    ok(client.post(SMS, json={"phone": phone}))
    assert (
        ok(client.post(LOGIN, json={"phone": phone, "code": code}))["user_id"]
        == result["user_id"]
    )


@pytest.mark.parametrize(
    "username",
    ["sales_chen", "teacher_lin", "manager_zhang", "admin", "stu_zhangmingyu"],
)
def test_scope_and_staff_chat(client, username):
    login = {"username": username, "password": settings.demo_password}
    student = username == "stu_zhangmingyu"
    scope = "portal" if student else "workbench"
    profile = ok(client.post(LOGIN, json={**login, "portal_scope": scope}))
    denied = client.post(
        LOGIN, json={**login, "portal_scope": "workbench" if student else "portal"}
    )
    assert denied.status_code == 403
    if student:
        assert denied.json()["message"] == "非内部员工账号，请前往官网入口登录"
    else:
        assert denied.json()["message"] == "教职工账号请前往内部员工工作台登录"
        response = client.post(CHAT, headers=auth(profile), json={"query": "你好"})
        assert response.status_code == 403
        assert response.json()["message"] == "教职工请前往内部员工工作台使用企业助手"


def test_direct_enrollment_replaces_all_sessions(client, headers):
    phone = "18800007004"
    old = register(client, phone)
    login = {"username": phone, "password": settings.demo_password}
    second = ok(client.post(LOGIN, json=login))
    staff = headers("employee")
    request = {
        "phone": phone,
        "student_no": "PORTAL04",
        "school": "示例学院",
        "class_teacher_id": 3,
    }
    for external in (auth(old), headers("student")):
        assert client.post(ENROLL, headers=external, json=request).status_code == 403
    ok(client.post(ENROLL, headers=staff, json={**request, "preview_only": True}))
    assert ok(client.get(ME, headers=auth(old)))["role_code"] == "prospect"
    enrolled = ok(client.post(ENROLL, headers=staff, json=request))
    assert enrolled["user_id"] == old["user_id"] and enrolled["role_code"] == "student"
    assert "session_token" not in enrolled and phone not in str(enrolled)
    for profile in (old, second):
        assert client.get(ME, headers=auth(profile)).status_code == 401
    with transaction() as db:
        db.execute(
            "SELECT revoked FROM sys_auth_session WHERE user_id=%s AND role_code='prospect'",
            (old["user_id"],),
        )
        assert [r["revoked"] for r in db.fetchall()] == [1, 1]
    fresh = ok(client.post(LOGIN, json=login))
    assert fresh["student_id"] == enrolled["student_id"]
    assert fresh["basic_profile"]["school"] == "示例学院"
    assert fresh["basic_profile"]["class_teacher_name"] == "林班主任"
    assert client.post(ENROLL, headers=staff, json=request).status_code == 409


def issue_code(client, staff, **values):
    request = {"issue_binding_code_only": True, **values}
    issued = ok(client.post(ENROLL, headers=staff, json=request))
    assert issued["expire_time"] and issued["student_no"] == values["student_no"]
    assert 0 < len(issued["binding_code"]) <= 32
    return {"binding_code": issued["binding_code"]}


@pytest.mark.parametrize("by_number", [False, True])
def test_activation_uses_code_once_and_refreshes_profile(client, headers, by_number):
    phone = "18800007005" if by_number else "18800007006"
    old = register(client, phone)
    staff = headers("team_leader")
    number = "PORTAL" + phone[-2:]
    code = issue_code(
        client, staff, user_id=old["user_id"], student_no=number, major="金融"
    )
    identity = {"phone": phone, "student_no": number}
    request = identity if by_number else code
    assert client.post(ACTIVATE, json=request).status_code == 401
    assert client.post(ACTIVATE, headers=staff, json=request).status_code == 403
    assert (
        client.post(ACTIVATE, headers=auth(old), json={**code, **identity}).status_code
        == 422
    )
    ok(client.post(ACTIVATE, headers=auth(old), json={**request, "preview_only": True}))
    assert ok(client.get(ME, headers=auth(old)))["role_code"] == "prospect"
    new = ok(client.post(ACTIVATE, headers=auth(old), json=request))
    assert (
        new["session_token"] != old["session_token"]
        and new["user_id"] == old["user_id"]
    )
    assert new["role_code"] == "student" and new["can_enter_student_center"] is True
    assert (
        new["basic_profile"]["student_no"] == number
        and new["basic_profile"]["major"] == "金融"
    )
    assert ok(client.get(ME, headers=auth(new)))["student_id"] == new["student_id"]
    assert client.get(ME, headers=auth(old)).status_code == 401
    assert client.post(ACTIVATE, headers=auth(new), json=code).status_code == 409
    with transaction() as db:
        db.execute(
            "SELECT status,used_by_user_id,used_at FROM student_activation_code WHERE code=%s",
            (code["binding_code"],),
        )
        row = db.fetchone()
        assert (
            row["status"] == "used"
            and row["used_by_user_id"] == old["user_id"]
            and row["used_at"]
        )
        db.execute(
            "SELECT user_id,status FROM student_info WHERE id=%s", (new["student_id"],)
        )
        assert db.fetchone() == {"user_id": old["user_id"], "status": "active"}


def test_preissued_code_needs_phone_match_and_proof(client, headers):
    phone = "18800007007"
    identity = {"phone": phone, "student_no": "PORTAL07"}
    code = issue_code(client, headers("manager"), **identity)
    stranger = auth(register(client, "18800007008"))
    for payload in (identity, code):
        assert client.post(ACTIVATE, headers=stranger, json=payload).status_code == 403
    owner = auth(register(client, phone))
    assert client.post(ACTIVATE, headers=owner, json=identity).status_code == 400
    ok(client.post(ACTIVATE, headers=owner, json=code))
    assert client.post(ACTIVATE, headers=stranger, json=code).status_code == 400


def test_expired_code_cannot_activate_either_way(client, headers):
    phone = "18800007009"
    prospect = auth(register(client, phone))
    identity = {"phone": phone, "student_no": "PORTAL09"}
    code = issue_code(client, headers("admin"), **identity)
    with transaction() as db:
        db.execute(
            "UPDATE student_activation_code SET expire_time=NOW()-INTERVAL 1 SECOND WHERE code=%s",
            (code["binding_code"],),
        )
    for payload in (identity, code):
        assert client.post(ACTIVATE, headers=prospect, json=payload).status_code == 400
    assert ok(client.get(ME, headers=prospect))["role_code"] == "prospect"


def test_recheck_enrollment_ownership_at_redemption(client, headers):
    phone = "18800007010"
    owner = auth(register(client, phone))
    staff = headers("admin")
    identity = {"phone": phone, "student_no": "SG2026001"}
    assert client.post(ENROLL, headers=staff, json=identity).status_code == 409
    assert client.post(ACTIVATE, headers=owner, json=identity).status_code == 409
    code = issue_code(client, staff, phone=phone, student_no="PORTAL10")
    # 模拟发码后，签约记录被改为指向已激活学生。
    with transaction() as db:
        db.execute(
            "UPDATE student_activation_code SET student_id=1, student_no='SG2026001' WHERE code=%s",
            (code["binding_code"],),
        )
    assert client.post(ACTIVATE, headers=owner, json=code).status_code == 409
    with transaction() as db:
        db.execute("SELECT user_id FROM student_info WHERE id=1")
        assert db.fetchone()["user_id"] == 5
        db.execute(
            "SELECT status FROM student_activation_code WHERE code=%s",
            (code["binding_code"],),
        )
        assert db.fetchone()["status"] == "unused"
    assert ok(client.get(ME, headers=owner))["role_code"] == "prospect"


def test_activate_own_preassigned_record(client):
    phone = "18800007011"
    profile = register(client, phone)
    with transaction() as db:
        db.execute(
            "INSERT INTO student_info(user_id, student_no) VALUES (%s,'PORTAL11')",
            (profile["user_id"],),
        )
        student_id = db.lastrowid
    active = ok(
        client.post(
            ACTIVATE,
            headers=auth(profile),
            json={"phone": phone, "student_no": "PORTAL11"},
        )
    )
    assert active["student_id"] == student_id


@pytest.fixture
def m2(monkeypatch, tmp_path):
    path = tmp_path / "flows.json"
    monkeypatch.setattr(
        settings, "wecom_portal_config", str(BASE / "config/wecom_portal.json")
    )
    monkeypatch.setattr(settings, "wecom_portal_overrides_path", str(path))
    monkeypatch.setattr(settings, "wecom_flow_keys", {M2: secrets.token_hex()})
    return path


def test_chat_routes_and_memory(client, headers, m2, monkeypatch):
    request = {"query": "我想咨询课程"}
    visitor = ok(client.post(CHAT, json=request))
    assert visitor["source"] == "local_rule" and visitor["answer"]
    assert (
        visitor["route"] == "customer_service" and visitor["memory_mode"] == "browser"
    )
    m2.write_text(json.dumps({"flows": {M2: {"enabled": True}}}), encoding="utf-8")
    monkeypatch.setattr(settings, "wecom_flow_keys", {})
    prospect = auth(register(client, "18800007012"))
    reply = ok(
        client.post(
            CHAT, headers=prospect, json={**request, "conversation_id": "browser-id"}
        )
    )
    assert reply["source"] == "local_rule" and reply["conversation_id"] == "browser-id"
    assert reply["route"] == "customer_service" and reply["memory_mode"] == "browser"
    assert (
        client.post(
            CHAT, headers={"X-Session-Token": "invalid"}, json=request
        ).status_code
        == 401
    )
    student = headers("student")
    result = ok(client.post(CHAT, headers=student, json={"query": "我的请假和成绩"}))
    assert result["route"] == "student_service" and result["memory_mode"] == "server"
    assert result["followups"] == ["成绩"]
    next_turn = ok(client.post(CHAT, headers=student, json={"query": "继续"}))
    assert not next_turn["followups"] and "暂无待继续" not in next_turn["answer"]


def test_customer_chat_limits_history_and_cleans_output(client, m2, monkeypatch):
    m2.write_text(json.dumps({"flows": {M2: {"enabled": True}}}), encoding="utf-8")
    remote = Mock()
    remote.json.return_value = {
        "answer": "<Think>内部\n过程</think>联系 18800007013",
        "conversation_id": "new",
    }
    send = Mock(return_value=remote)
    monkeypatch.setattr(dify.httpx, "post", send)
    history = [{"query": f"第{n}问", "answer": "邮箱 a@example.org"} for n in range(11)]
    body = {
        "query": "18800007013 咨询",
        "client_history": history,
        "conversation_id": "prior",
    }
    reply = ok(client.post(CHAT, json=body))
    assert reply["source"] == "dify" and reply["conversation_id"] == "new"
    assert reply["answer"] == "联系 188****7013"
    outgoing = send.call_args.kwargs["json"]
    assert outgoing["conversation_id"] == "prior"
    assert (
        "第0问" not in outgoing["query"]
        and "第1问" in outgoing["query"]
        and "第10问" in outgoing["query"]
    )
    assert "a@example.org" not in str(outgoing) and "18800007013" not in str(outgoing)
    assert "session_token" not in str(outgoing)


def test_competing_registrations_and_enrollments(client, headers):
    phone = "18800007014"

    def apply(username):
        return client.post(
            REGISTER,
            json={
                "phone": phone,
                "username": username,
                "password": settings.demo_password,
                "real_name": "并发注册",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(apply, ["parallel1", "parallel2"]))
        assert sorted(r.status_code for r in responses) == [200, 409]
        other = register(client, "18800007015")
        staff = headers("admin")

        def enroll(uid):
            return client.post(
                ENROLL, headers=staff, json={"user_id": uid, "student_no": "CONCURRENT"}
            )

        first = ok(next(r for r in responses if r.status_code == 200))
        results = list(pool.map(enroll, [first["user_id"], other["user_id"]]))
        assert sorted(r.status_code for r in results) == [200, 409]


def test_activation_rollback_and_sms_verified_preissue(client, headers, monkeypatch):
    phone = "18800007016"
    request = {"phone": phone, "student_no": "PORTAL16"}
    code = issue_code(client, headers("admin"), **request)
    ok(client.post(SMS, json={"phone": phone, "scene": "register"}))
    old = ok(
        client.post(
            REGISTER,
            json={
                "real_name": "短信核验",
                "phone": phone,
                "code": settings.sms_test_code,
            },
        )
    )
    with monkeypatch.context() as patch:
        patch.setattr(
            auth_service, "issue", Mock(side_effect=RuntimeError("模拟签发失败"))
        )
        with pytest.raises(RuntimeError, match="模拟签发失败"):
            client.post(ACTIVATE, headers=auth(old), json=request)
    assert ok(client.get(ME, headers=auth(old)))["role_code"] == "prospect"
    with transaction() as db:
        db.execute(
            "SELECT status FROM student_activation_code WHERE code=%s",
            (code["binding_code"],),
        )
        assert db.fetchone()["status"] == "unused"
        assert not db.execute(
            "SELECT id FROM student_info WHERE user_id=%s", (old["user_id"],)
        )
    assert (
        ok(client.post(ACTIVATE, headers=auth(old), json=request))["role_code"]
        == "student"
    )


def test_m2_workflow_fallback_and_student_isolation(client, m2, monkeypatch, headers):
    m2.write_text(
        json.dumps(
            {
                "flows": {
                    M2: {
                        "enabled": True,
                        "kind": "dify_workflow",
                        "input_field": "text",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    workflow = Mock(side_effect=[{"text": "<think>思考</think>示例客服"}, {}])
    monkeypatch.setattr(dify, "workflow", workflow)
    payload = {
        "query": "费用",
        "client_history": [{"role": "user", "content": "咨询 18800007017"}],
    }
    visitor = ok(client.post(CHAT, json=payload))
    assert visitor["answer"] == "示例客服"
    assert "188****7017" in workflow.call_args.args[2]["text"]
    local = ok(
        client.post(
            CHAT, json={**payload, "conversation_id": visitor["conversation_id"]}
        )
    )
    assert local["source"] == "local_rule" and "费用" in local["answer"]
    assert local["conversation_id"] == visitor["conversation_id"]
    assert workflow.call_args_list[0].args[1] == workflow.call_args_list[1].args[1]
    send = Mock(
        return_value={
            "answer": "<think>思考</think>学生答复",
            "conversation_id": "next",
        }
    )
    monkeypatch.setattr(assistant, "invoke", send)
    result = ok(
        client.post(
            CHAT,
            headers=headers("student"),
            json={**payload, "conversation_id": "student-id"},
        )
    )
    assert result["answer"] == "学生答复" and result["followups"] == []
    assert send.call_args.args[2]["query"] == "费用"
    assert send.call_args.args[2]["conversation_id"] == "student-id"
