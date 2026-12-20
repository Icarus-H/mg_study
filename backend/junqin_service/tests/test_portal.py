"""官网身份转换用真实临时库，M2 出站用替身。"""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest

from app.clients import dify
from app.core.config import BASE, settings
from app.core.db import transaction
from app.schemas.portal import ButlerChat, Turn
from app.services import assistant, portal, signup
from app.services import auth as auth_service

API = "/api/junqin"
REGISTER = API + "/portal/register"
ACTIVATE = API + "/portal/activate-student"
ENROLL = API + "/workbench/students/enroll"
CHAT = API + "/portal/chat"
FAQS = API + "/portal/faqs"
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
        body = {"query": "你好", "entry_intent": "leave"}
        assert client.post(CHAT, headers=auth(profile), json=body).status_code == 403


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


def test_public_faqs_filter_deduplicate_and_mask(client):
    initial = ok(client.get(FAQS))
    with transaction() as db:
        db.executemany(
            """INSERT INTO faq_item(category, question, answer, status)
            VALUES ('测试分类', %s, %s, %s)""",
            [
                ("  测试咨询 18800007019？", "  a@example.org  ", 1),
                ("测试 咨询18800007019!。", "重复", 1),
                ("测试咨询（常见问题变体 42）", "压测", 1),
                ("停用咨询", "停用", 0),
            ],
        )
        db.execute("SELECT MIN(id) AS id FROM faq_item WHERE category='测试分类'")
        first_id = db.fetchone()["id"]
    result = ok(client.get(FAQS))
    assert result["total"] == initial["total"] + 1
    assert result["categories"] == [*initial["categories"], "测试分类"]
    filtered = ok(client.get(FAQS, params={"category": "测试分类"}))
    assert filtered["categories"] == result["categories"]
    assert filtered["total"] == 1
    assert (
        filtered["faqs"]
        == result["faqs"][-1:]
        == [
            {
                "id": first_id,
                "category": "测试分类",
                "question": "测试咨询 188****7019？",
                "answer": "***@***",
                "hit_count": 0,
            }
        ]
    )
    assert ok(client.get(FAQS, params={"category": "未找到"}))["total"] == 0


@pytest.fixture
def m2(monkeypatch, tmp_path):
    path = tmp_path / "flows.json"
    monkeypatch.setattr(
        settings, "wecom_portal_config", str(BASE / "config/wecom_portal.json")
    )
    monkeypatch.setattr(settings, "wecom_portal_overrides_path", str(path))
    monkeypatch.setattr(settings, "wecom_flow_keys", {M2: secrets.token_hex()})
    monkeypatch.setattr(httpx, "get", Mock(side_effect=httpx.ReadTimeout("timeout")))
    return path


@pytest.mark.parametrize("role", ["guest", "prospect", "student"])
def test_chat_entry_cards_by_role(client, headers, m2, role):
    if role == "student":
        identity = headers("student")
        routes = {
            "leave": "student/leave",
            "feedback": "student/feedback",
            "scores": "student/scores",
            "academic": "student/academic",
            "progress": "student/progress",
        }
        other = "event_signup"
    else:
        identity = auth(register(client, "18800007018")) if role == "prospect" else {}
        routes = {
            "event_signup": "events",
            "contact_advisor": "account",
            "course_recommend": "projects",
            "faq": "faq",
            "business_query": "account/activate",
        }
        other = "leave"

    for intent, fragment in routes.items():
        body = {"query": "咨询 /workbench/ 18800007018", "entry_intent": intent}
        reply = ok(client.post(CHAT, headers=identity, json=body))
        (card,) = reply["cards"]
        assert set(card) == {"type", "label", "target"}
        assert card["type"] == "navigate" and card["label"]
        assert card["target"] == f"/portal/#{fragment}"
        assert "/workbench/" not in str(card) and "18800007018" not in str(card)
        if intent == "event_signup":
            assert "活动报名" in reply["answer"]

    for intent in ("general_chat", other):
        body = {"query": "活动和请假", "entry_intent": intent}
        assert ok(client.post(CHAT, headers=identity, json=body))["cards"] == []


def test_chat_unknown_intent(client):
    body = {"query": "你好", "entry_intent": "/workbench/"}
    assert client.post(CHAT, json=body).status_code == 422


def test_chat_routes_and_memory(client, headers, m2, monkeypatch):
    request = {"query": "我想咨询课程"}
    visitor = ok(client.post(CHAT, json=request))
    assert visitor["source"] == "local_rule" and visitor["answer"]
    assert visitor["cards"][0]["target"] == "/portal/#projects"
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
    assert reply["source"] == "local_rule" and reply["conversation_id"] == ""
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
    assert [card["target"] for card in result["cards"]] == [
        "/portal/#student/leave",
        "/portal/#student/scores",
    ]
    next_turn = ok(client.post(CHAT, headers=student, json={"query": "继续"}))
    assert next_turn["cards"] == []
    assert not next_turn["followups"] and "暂无待继续" not in next_turn["answer"]


def test_chat_live_facts(client, m2, monkeypatch):
    m2.write_text(json.dumps({"flows": {M2: {"enabled": True}}}), encoding="utf-8")
    monkeypatch.setattr(settings, "lvqing_base_url", "https://catalog.invalid/")
    project = {
        "project_name": "示例学院预科",
        "category": "国际预科",
        "price": 12345,
        "duration": "9 个月",
        "description": "不应发送的详情",
    }
    event = {
        "event_name": "留学讲座（冬季专场）",
        "start_time": "2027-01-02 09:30",
        "location": "西厅 18800007019",
        "remaining": 0,
    }

    def catalog(url, *, timeout, trust_env):
        assert timeout == 1.5 and trust_env is False
        data = {
            "https://catalog.invalid/api/lvqing/projects": {"projects": [project] * 80},
            "https://catalog.invalid/api/lvqing/events?include_ended=false": {
                "events": [event]
            },
        }[url]
        return httpx.Response(
            200, request=httpx.Request("GET", url), json={"code": 0, "data": data}
        )

    get = Mock(side_effect=catalog)
    send = Mock(return_value={"answer": "已查询"})
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(dify, "invoke", send)
    ok(client.post(CHAT, json={"query": "你好"}))
    get.assert_not_called()
    assert send.call_args.args[2]["query"] == "你好"
    for request in (
        {"query": "请介绍一下", "entry_intent": "faq"},
        {"query": "项目价格"},
    ):
        ok(client.post(CHAT, json=request))
        params = send.call_args.args[2]
        assert params["inputs"] == {}
        query = params["query"]
        expected_question = (
            "【常见问题】请介绍一下" if request.get("entry_intent") else "项目价格"
        )
        assert query.startswith(expected_question)
        facts_start = query.index("站内实时数据与 FAQ")
        assert len(query[facts_start:]) <= 2000
        for fact in (
            "示例学院预科",
            "国际预科",
            "12345",
            "9 个月",
            "留学讲座（冬季专场）",
            "2027-01-02 09:30",
            "西厅 188****7019",
            "余0席",
            "注册潜客签约后可在个人中心用绑定码或学号+注册手机激活学籍",
        ):
            assert fact in query
        assert "不应发送的详情" not in query and "18800007019" not in query


def test_chat_catalog_timeout_and_local_activation(client, m2, monkeypatch):
    m2.write_text(json.dumps({"flows": {M2: {"enabled": True}}}), encoding="utf-8")
    send = Mock(side_effect=[{"answer": "请核实"}, {}, {}])
    monkeypatch.setattr(dify, "invoke", send)
    reply = ok(client.post(CHAT, json={"query": "近期活动"}))
    assert httpx.get.call_count == 2
    assert reply["answer"] == "请核实" and reply["source"] == "dify"
    assert send.call_args.args[2]["query"].startswith("近期活动\n站内实时数据与 FAQ")
    for body in ({"query": "帮助", "entry_intent": "faq"}, {"query": "签约后怎么办"}):
        reply = ok(client.post(CHAT, json=body))
        assert reply["source"] == "local_rule"
        assert "绑定码或学号+注册手机激活学籍" in reply["answer"]
        assert "活动报名" not in reply["answer"]


@pytest.mark.parametrize("prospect", [False, True])
def test_customer_chat_limits_history_and_cleans_output(
    client, m2, monkeypatch, prospect
):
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
        "entry_intent": "event_signup",
        "client_history": history,
        "conversation_id": "prior",
    }
    identity = auth(register(client, "18800007013")) if prospect else {}
    reply = ok(client.post(CHAT, json=body, headers=identity))
    assert reply["source"] == "dify" and reply["conversation_id"] == ""
    assert reply["memory_mode"] == "browser"
    assert reply["answer"] == "联系 188****7013"
    assert reply["cards"][0]["target"] == "/portal/#events"
    outgoing = send.call_args.kwargs["json"]
    assert outgoing["inputs"] == {}
    assert outgoing["query"].startswith("本轮问题：【活动报名】188****7013 咨询")
    assert "站内实时数据与 FAQ" in outgoing["query"]
    assert "conversation_id" not in outgoing
    faq = ok(client.get(FAQS))["faqs"][0]
    assert faq["question"] in outgoing["query"] and faq["answer"] in outgoing["query"]
    assert "常见问题变体" not in outgoing["query"]
    assert (
        "第0问" not in outgoing["query"]
        and "第1问" in outgoing["query"]
        and "第10问" in outgoing["query"]
    )
    assert "a@example.org" not in str(outgoing) and "18800007013" not in str(outgoing)
    assert "session_token" not in str(outgoing)


def test_live_facts_prioritize_matches_and_tolerate_missing_cursor(m2, monkeypatch):
    assert "系统指引" in portal._live_facts(object(), "faq", "申请")
    rows = [{"question": f"其他问题{i}", "answer": "长" * 3000} for i in range(8)]
    rows.append({"question": "目标院校？", "answer": "请查看招生简章"})
    monkeypatch.setattr(portal, "list_faqs", lambda db: {"faqs": rows})
    facts = portal._live_facts(None, None, "请问目标院校")
    assert len(facts) <= 2000
    assert facts.index("请查看招生简章") < facts.index("其他问题")


def test_portal_context_places_current_question_first_and_filters_old_country():
    context = portal._context(
        "英国公立大学学费政策呢？",
        [
            Turn(query="新加坡2+2四年学费多少？", answer="请查看新加坡项目资料"),
            Turn(query="还有哪些材料？", answer="可以准备成绩单"),
        ],
    )
    assert context.startswith("本轮问题：英国公立大学学费政策呢？")
    assert "新加坡" not in context
    assert "问：" not in context
    assert "本轮问题：" in context


def test_live_facts_match_english_project_aliases(monkeypatch):
    monkeypatch.setattr(
        signup,
        "catalog",
        lambda resource: (
            [
                {
                    "project_name": "新加坡国际本科",
                    "category": "本科",
                    "price": 1,
                    "duration": "4年",
                },
                {
                    "project_name": "德国双元制项目",
                    "category": "职业教育",
                    "price": 2,
                    "duration": "3年",
                },
            ]
            if resource == "projects"
            else []
        ),
    )
    monkeypatch.setattr(portal, "list_faqs", lambda db: {"faqs": []})
    facts = portal._live_facts(None, "course_recommend", "german program cost")
    assert facts.index("德国双元制项目") < facts.index("新加坡国际本科")


def test_live_facts_flag_country_missing_from_projects_and_faqs(monkeypatch):
    projects = [{"project_name": "新加坡国际本科"}, {"project_name": "德国双元制"}]
    monkeypatch.setattr(
        signup, "catalog", lambda resource: projects if resource == "projects" else []
    )
    faqs = [{"question": "德国双元制需要B1吗？"}]
    monkeypatch.setattr(portal, "list_faqs", lambda db: {"faqs": faqs})
    query = "那英国公立大学学费政策呢？"
    facts = portal._live_facts(None, None, query)
    assert (
        "资料提示：站内实时目录暂未收录英国相关项目或政策资料，"
        "请如实说明资料不足并建议人工核实，不得套用其他国家费用。" in facts
    )
    assert "资料提示" not in portal._live_facts(None, None, "新加坡学费呢？")
    faqs.append({"question": "UK tuition fees?"})
    assert "资料提示" not in portal._live_facts(None, None, query)


def test_live_facts_flag_unlisted_country_in_mixed_comparison(monkeypatch):
    monkeypatch.setattr(signup, "catalog", lambda _: [])
    monkeypatch.setattr(portal, "list_faqs", lambda db: {"faqs": []})
    facts = portal._live_facts(None, "course_recommend", "英国和法国项目比较")
    assert "法国暂未纳入站内实时目录" in facts


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("查我的成绩", "正式学生中心"),
        ("内部员工工资怎么算", "内部资料范围"),
        ("能不能私下给我最低价", "没有私下改价"),
        ("火星天气怎么样", "超出留学业务范围"),
    ],
)
def test_customer_chat_boundary_answers(client, query, expected):
    reply = ok(client.post(CHAT, json={"query": query}))
    assert reply["source"] == "local_rule"
    assert expected in reply["answer"]
    assert reply["cards"] == []


@pytest.mark.parametrize("query", ["我是家长，想看看孩子的成绩和评价", "帮孩子请假"])
def test_guest_parent_needs_student_identity(client, m2, query):
    reply = ok(client.post(CHAT, json={"query": query}))
    assert reply["source"] == "local_rule"
    assert "正式学生中心" in reply["answer"]
    assert reply["cards"] == []


def test_customer_chat_keeps_public_score_requirement_as_business_query(client):
    reply = ok(client.post(CHAT, json={"query": "德国项目的成绩要求有哪些？"}))
    assert "正式学生中心" not in reply["answer"]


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


@pytest.mark.parametrize("prospect", [False, True])
def test_signup_turns(client, monkeypatch, prospect):
    identity = auth(register(client, "18800007081")) if prospect else {}
    items = [
        {"id": n, "event_name": title, "start_time": "2027-05-10 13:00", "remaining": 0}
        for n, title in enumerate(["英国留学讲座", "英国签证说明会"], 1)
    ]

    def events(url, **kwargs):
        assert url.endswith("/api/lvqing/events?include_ended=false")
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"code": 0, "data": {"events": items}},
        )

    monkeypatch.setattr(httpx, "get", events)
    submit = Mock(
        return_value=httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.invalid"),
            json={"code": 0, "data": {"status": "waitlisted", "waitlist_position": 3}},
        )
    )
    monkeypatch.setattr(httpx, "post", submit)

    def ask(query, previous=None):
        return ok(
            client.post(
                CHAT,
                headers=identity,
                json={"query": query, "pending_action": previous},
            )
        )

    options = ask("我想报名英国")["pending_action"]
    assert "2. 英国签证" in options["summary"]
    name = ask("2", options)["pending_action"]
    assert name["stage"] == "collecting" and "姓名" in name["summary"]
    contact = ask("小明", name)["pending_action"]
    invalid = ask("不正确", contact)["pending_action"]
    reply = ask("tester@example.org 备注：晚到", invalid)
    card = reply["pending_action"]
    assert card["stage"] == "awaiting_confirm" and "tester" not in str(reply)
    assert card["fields"]["联系方式"] == "***@***"
    assert "候补" in card["fields"]["名额"]
    submit.assert_not_called()
    assert "第 3 位" in ask("确认报名", card)["answer"]
    assert submit.call_args.args[0].endswith("/events/2/register")
    assert submit.call_args.kwargs["json"] == {
        "customer_name": "小明",
        "contact_info": "tester@example.org",
        "remark": "晚到",
    }
    assert "失效" in ask("确认", card)["answer"]
    another = ask("预约签证讲座")["pending_action"]
    assert "取消" in ask("取消操作", another)["answer"]
    assert "失效" in ask("确认", another)["answer"]
    submit.assert_called_once()


@pytest.mark.parametrize(
    "query,index,name,phone",
    [
        ("选1，我叫测试访客，手机号13800001234", 0, "测试访客", "13800001234"),
        ("我选第1场，测试访客，13800001234", 0, "测试访客", "13800001234"),
        ("报名2，我叫张三，13900005678", 1, "张三", "13900005678"),
        ("我要选 第2个！电话：13900005678，名字：张三。", 1, "张三", "13900005678"),
    ],
)
def test_signup_combined_reply(client, monkeypatch, query, index, name, phone):
    from app.services import signup

    events = [{"id": 7, "event_name": "春季讲座"}, {"id": 9, "event_name": "秋季讲座"}]
    monkeypatch.setattr(signup, "catalog", lambda _: events)
    register = Mock(return_value="报名成功")
    monkeypatch.setattr(signup, "register", register)
    options = ok(client.post(CHAT, json={"query": "报名活动"}))["pending_action"]
    reply = ok(client.post(CHAT, json={"query": query, "pending_action": options}))
    card = reply["pending_action"]
    assert card["stage"] == "awaiting_confirm"
    assert card["fields"]["活动名称"] == events[index]["event_name"]
    assert card["fields"]["联系方式"] == phone[:3] + "****" + phone[-4:]
    assert card["fields"]["姓名"] == name
    assert f"姓名：{name}" in reply["answer"]
    assert phone not in str(reply)
    register.assert_not_called()
    ok(client.post(CHAT, json={"query": "确认报名", "pending_action": card}))
    register.assert_called_once_with(
        events[index]["id"], {"customer_name": name, "contact_info": phone}
    )


@pytest.mark.parametrize(
    "choice", ["1", "第1场", "春季", "我想选1号", "选择1", "参加1"]
)
def test_signup_selection_only(choice):
    from app.services import signup

    draft = {
        "args": {},
        "options": [{"event_name": "春季讲座"}, {"event_name": "秋季讲座"}],
    }
    assert "姓名" in signup.collect(draft, choice)
    assert draft["event"]["event_name"] == "春季讲座" and not draft["args"]


def test_signup_expired_or_unavailable(client, monkeypatch):
    from app.services import signup

    monkeypatch.setattr(signup, "catalog", lambda _: [])
    assert "稍后" in ok(client.post(CHAT, json={"query": "报名活动"}))["answer"]
    monkeypatch.setattr(
        signup, "catalog", lambda _: [{"id": 1, "event_name": "冬季讲座"}]
    )
    draft = ok(client.post(CHAT, json={"query": "报名冬季"}))["pending_action"]
    import time

    now = time.time()
    with monkeypatch.context() as patch:
        patch.setattr(time, "time", lambda: now + 86401)
        expired = ok(client.post(CHAT, json={"query": "确认", "pending_action": draft}))
        assert "失效" in expired["answer"] and not expired.get("pending_action")


def test_expired_signup_passes_non_keyword_query_to_customer_chat(
    client, monkeypatch, m2
):
    import time

    monkeypatch.setattr(
        signup, "catalog", lambda _: [{"id": 1, "event_name": "冬季讲座"}]
    )
    draft = ok(client.post(CHAT, json={"query": "报名活动"}))["pending_action"]
    expired_at = time.time() + 86401
    monkeypatch.setattr(time, "time", lambda: expired_at)
    query = "公司简称是什么？"
    reply = ok(client.post(CHAT, json={"query": query, "pending_action": draft}))
    assert reply["answer"] == portal._local_answer(query)
    assert "pending_action" not in reply


def test_signup_requested_distinguishes_project_qualification():
    for query in (
        "德国项目的报名要求有哪些？",
        "如果已满36岁，高中学历，德语B1，可以报名中德精英人才共建计划吗？",
        "新加坡项目报名费用是多少？",
    ):
        assert not signup.requested(query)
    for query in (
        "我要报名活动",
        "报名活动",
        "我想报名英国",
        "预约签证讲座",
        "我想报名夏季",
    ):
        assert signup.requested(query)


def test_signup_draft_does_not_block_independent_consultation(client, monkeypatch):
    monkeypatch.setattr(
        signup, "catalog", lambda _: [{"id": 1, "event_name": "英国讲座"}]
    )
    draft = ok(client.post(CHAT, json={"query": "报名活动"}))["pending_action"]
    reply = ok(
        client.post(
            CHAT,
            json={
                "query": "新加坡2+2国际本科班四年学费一共多少？",
                "pending_action": draft,
            },
        )
    )
    assert "pending_action" not in reply
    assert "费用" in reply["answer"] or "学费" in reply["answer"]

    stale = {**draft, "payload": {"revision": "stale"}}
    confirm = ok(client.post(CHAT, json={"query": "确认", "pending_action": stale}))
    assert "失效" in confirm["answer"]
    cancelled = ok(client.post(CHAT, json={"query": "取消", "pending_action": stale}))
    assert "取消" in cancelled["answer"]


def test_project_card_clears_old_event_signup_draft(client, monkeypatch):
    monkeypatch.setattr(
        signup, "catalog", lambda _: [{"id": 1, "event_name": "英国讲座"}]
    )
    draft = ok(client.post(CHAT, json={"query": "报名活动"}))["pending_action"]
    reply = ok(
        client.post(
            CHAT,
            json={
                "query": "有哪些留学项目？",
                "entry_intent": "course_recommend",
                "pending_action": draft,
            },
        )
    )
    assert "pending_action" not in reply


def test_customer_continuation_extracts_unanswered_subquestion():
    query, continued = portal._continuation_query(
        "继续",
        [
            Turn(
                query="新加坡2+2学费多少？英国签证需要哪些材料？",
                answer="先回答了前一个问题，请重发下一问。",
            )
        ],
    )
    assert continued and query == "英国签证需要哪些材料"


def test_student_chat_transactions(client, headers):
    student = headers("student")

    def ask(query, previous=None):
        return ok(
            client.post(
                CHAT, headers=student, json={"query": query, "pending_action": previous}
            )
        )

    start = ask("我要请假")["pending_action"]
    assert start["stage"] == "collecting" and start["action_type"] == "leave_create"
    sick = ask("病假", start)["pending_action"]
    dates = ask("2027-06-01 09:00 至 2027-06-01 12:00", sick)["pending_action"]
    preview = ask("复查", dates)
    card = preview["pending_action"]
    assert card["fields"]["请假类型"] == "病假" and card["stage"] == "awaiting_confirm"
    assert "确认" in card["confirm_hint"] and preview["pending_confirmation"]
    assert "#" in ask("确认执行", card)["answer"]
    assert (
        client.post(
            CHAT, headers=student, json={"query": "确认", "pending_action": card}
        ).status_code
        == 409
    )
    assert (
        client.post(CHAT, headers=student, json={"query": "同意请假 #1"}).status_code
        == 403
    )
    complaint = ask("我要投诉")["pending_action"]
    feedback = ask("宿舍漏水，联系 18800007081", complaint)
    assert feedback["pending_action"]["action_type"] == "feedback_create"
    assert "摘要" in feedback["preview"] and "18800007081" not in str(feedback)
    assert not ask("取消操作", feedback["pending_action"]).get("pending_action")


def test_visitor_cookie_renews(client, headers, m2):
    previous = None
    for _ in range(2):
        response = client.post(CHAT, json={"query": "你好"})
        ok(response)
        cookie = response.headers["set-cookie"]
        assert "Max-Age=86400" in cookie and "HttpOnly" in cookie
        assert "SameSite=lax" in cookie and f"Path={CHAT}" in cookie
        current = response.cookies["portal_visitor"]
        assert current and (previous is None or current == previous)
        previous = current
    response = client.post(CHAT, headers=headers("student"), json={"query": "成绩"})
    assert "set-cookie" not in response.headers


BUTLER = API + "/portal/butler/chat"


@pytest.mark.parametrize("field", ["content", "reply", "answer"])
def test_butler_messages(client, headers, monkeypatch, field):
    monkeypatch.setattr(settings, "mock_base_services", False)
    text = "<think>内部</think><!--dify-deepseek-reasoning-->Hello"
    post = Mock(
        return_value=httpx.Response(
            200,
            request=httpx.Request("POST", "https://demo.invalid"),
            json={"code": 0, "data": {field: text, "conversation_id": "next"}},
        )
    )
    monkeypatch.setattr(httpx, "post", post)
    history = [{"query": "old", "answer": "old"}] * 10 + [
        {"role": "user", "content": "x" * 5000},
        {"role": "assistant", "content": "ok"},
        {"query": "计划", "answer": "了解"},
    ]
    body = {
        "language": "en",
        "client_history": history,
        "query": " hi ",
        "conversation_id": "first",
    }
    student = headers("student")
    result = ok(client.post(BUTLER, headers=student, json=body))
    assert result == {
        "source": "lvqing_m0_06",
        "conversation_id": "next",
        "answer": "Hello",
    }
    assert (
        post.call_args.args[0]
        == settings.lvqing_base_url.rstrip("/") + "/api/lvqing/llm/invoke"
    )
    assert post.call_args.kwargs["timeout"] == 45
    payload = post.call_args.kwargs["json"]
    assert payload["user_id"].startswith("student_") and payload["allow_fallback"]
    assert (
        payload["scene"] == "student_butler" and payload["conversation_id"] == "first"
    )
    messages = payload["messages"]
    assert len(messages) == 20 and len(messages[-5]["content"]) == 800
    assert messages[0]["role"] == "system" and "English" in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "hi"}
    assert [m["content"] for m in messages[-4:-1]] == ["ok", "计划", "了解"]
    assert "student_no" not in messages[0]["content"]


def test_butler_auth_mock_and_backup(client, headers, monkeypatch):
    body = {"query": "你好"}
    post = Mock(side_effect=httpx.ReadTimeout("unavailable"))
    invoke = Mock(
        return_value={
            "answer": "<think>内部</think><!--dify-deepseek-reasoning-->你好呀"
        }
    )
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(dify, "invoke", invoke)
    monkeypatch.setattr(settings, "dify_butler_api_key", "placeholder")
    assert client.post(BUTLER, json=body).status_code == 401
    assert (
        client.post(BUTLER, headers=headers("employee"), json=body).status_code == 403
    )
    student = headers("student")
    assert (
        ok(client.post(BUTLER, headers=student, json=body))["source"]
        == "local_fallback"
    )
    post.assert_not_called()
    invoke.assert_not_called()
    monkeypatch.setattr(settings, "mock_base_services", False)
    result = ok(client.post(BUTLER, headers=student, json=body))
    assert result["source"] == "dify_m0_06" and result["answer"] == "你好呀"
    assert "conversation_id" not in post.call_args.kwargs["json"]
    assert invoke.call_args.args[0] == "chat-messages"
    invoke.return_value = {}
    result = ok(client.post(BUTLER, headers=student, json=body))
    assert result["source"] == "local_fallback" and result["answer"]
    assert client.post(BUTLER, headers=student, json={"query": " "}).status_code == 422


def test_butler_only_uses_basic_student_fields():
    user = {
        "real_name": "小明",
        "phone": "private",
        "psych_alert": "private",
        "basic_profile": {
            "school": "示例学校",
            "major": "物理",
            "grade": "大三",
            "abroad_country": "新加坡",
            "student_no": "private",
            "negative_tags": "private",
            "risk_score": "private",
        },
    }
    messages = portal._butler_messages(user, ButlerChat(query="你好"))
    prompt = messages[0]["content"]
    for field in ("小明", "示例学校", "物理", "大三", "新加坡"):
        assert field in prompt
    assert "private" not in prompt
