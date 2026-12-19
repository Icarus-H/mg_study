import pytest
from pymysql.cursors import DictCursor

from app.core.config import settings
from app.core.db import transaction

API = "/api/junqin"
VERIFY = API + "/auth/verify-context"
DIFY_VERIFY = API + "/internal/dify/verify-session"


def ok(response):
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0 and body["message"] == "ok"
    return body["data"]


def test_invalid_session_and_body_precedence(client, headers):
    invalid = {
        "valid": False,
        "authorized": False,
        "identity": None,
        "basic_profile": {},
        "profile_summary": {},
        "visible_modules": [],
        "visible_menus": [],
        "capabilities": [],
    }
    assert ok(client.post(VERIFY)) == invalid
    bad = {"session_token": "invalid"}
    assert ok(client.post(VERIFY, headers=headers("admin"), json=bad)) == invalid
    assert ok(client.post(DIFY_VERIFY, json=bad))["allowed_actions"] == []


def test_student_summary_query_scope(client, headers, monkeypatch):
    student = headers("student")
    before = ok(client.post(VERIFY, headers=student))["profile_summary"]
    with transaction() as db:
        db.execute("""INSERT INTO academic_deadline
            (student_id,deadline_type,title,deadline,status) VALUES
            (1,'exam','个人',NOW()+INTERVAL 1 DAY,'pending'),
            (NULL,'exam','通用',NOW()+INTERVAL 2 DAY,'reminded'),
            (2,'exam','他人',NOW()+INTERVAL 1 DAY,'pending'),
            (1,'exam','过期',NOW()-INTERVAL 1 DAY,'pending'),
            (1,'exam','远期',NOW()+INTERVAL 8 DAY,'pending'),
            (1,'exam','完成',NOW()+INTERVAL 1 DAY,'done')""")

    queries = []
    original = DictCursor.execute

    def record(cursor, query, args=None):
        queries.append(query.lower())
        return original(cursor, query, args)

    monkeypatch.setattr(DictCursor, "execute", record)
    result = ok(client.post(VERIFY, headers=student))
    assert result["valid"] and result["authorized"]
    assert result["identity"] == {
        "user_id": 5,
        "student_id": 1,
        "real_name": "张明宇",
        "role_code": "student",
        "user_type": "student",
        "department": "新加坡2+2定向本科班",
        "phone": "139****0001",
    }
    assert result["basic_profile"] == {
        "student_no": "SG2026001",
        "school": "新加坡管理学院预科基地",
        "major": "国际商科",
        "grade": "2026级",
        "abroad_country": "新加坡",
        "class_teacher_name": "林班主任",
    }
    assert result["profile_summary"] == {
        "application_stage": "offer_received",
        "upcoming_deadline_count": before["upcoming_deadline_count"] + 2,
    }
    assert any("application_progress" in q for q in queries)
    for private in (
        "student_psych",
        "customer_profile",
        "match_score",
        "password_hash",
    ):
        assert private not in str(result) and private not in " ".join(queries)
    queries.clear()
    body = {"include_profile": False, "required_permission": "leave.approve"}
    denied = ok(client.post(VERIFY, headers=student, json=body))
    assert denied == {**result, "profile_summary": {}, "authorized": False}
    assert not any(
        "academic_deadline" in q or "application_progress" in q for q in queries
    )


@pytest.mark.parametrize(
    ("role", "modules", "permission", "allowed", "hidden"),
    [
        (
            "student",
            ["leave", "feedback", "scores", "chat", "M4"],
            "leave.create",
            "leave_create",
            "feedback_update",
        ),
        (
            "employee",
            ["manage", "chat", "M3"],
            "feedback.follow",
            "feedback_update",
            "score_list",
        ),
        (
            "team_leader",
            ["manage", "chat", "M3", "M5"],
            "leave.approve",
            "leave_preview",
            "leave_create",
        ),
        (
            "manager",
            ["manage", "chat", "M1", "M3", "M5"],
            "feedback.escalated_follow",
            "feedback_update",
            "leave_preview",
        ),
        (
            "admin",
            ["manage", "integration", "chat", "M1", "M2", "M3", "M4", "M5"],
            "integration.manage",
            "score_preview",
            "feedback_create",
        ),
    ],
)
def test_role_context(client, role, modules, permission, allowed, hidden):
    profile = ok(client.post(API + "/demo/switch-role", json={"role_code": role}))
    token = profile.pop("session_token")
    assert profile == ok(
        client.get(API + "/auth/me", headers={"X-Session-Token": token})
    )
    assert profile["demo_enabled"] is True and "password_hash" not in profile
    assert (
        profile["visible_modules"] == modules and permission in profile["capabilities"]
    )
    payload = {"session_token": token}
    context = ok(
        client.post(VERIFY, json={**payload, "required_permission": permission})
    )
    assert context["valid"] and context["authorized"]
    if role != "student":
        assert context["basic_profile"] == {
            k: profile[k] for k in ("department", "user_type")
        }
        assert context["profile_summary"] == {
            k: profile[k] for k in ("department", "role_code")
        }
    dify = ok(client.post(DIFY_VERIFY, json=payload))
    for key in ("visible_modules", "visible_menus", "capabilities", "basic_profile"):
        assert context[key] == dify[key] == profile[key]
    assert dify["valid"] and dify["role_code"] == role
    assert {"confirm", "cancel", "help", allowed} <= set(dify["allowed_actions"])
    assert hidden not in dify["allowed_actions"]


def test_login_without_demo(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_enabled", False)
    assert ok(client.get(API + "/auth/options")) == {"demo_enabled": False}
    login = {"username": "sales_chen", "password": settings.demo_password}
    profile = ok(client.post(API + "/auth/login", json=login))
    assert profile["demo_enabled"] is False
    assert (
        profile["real_name"] == "陈顾问"
        and profile["basic_profile"]["user_type"] == "employee"
    )
    assert (
        "password_hash" not in profile and "feedback.follow" in profile["capabilities"]
    )
