import secrets

from fastapi import HTTPException

from app.core.auth import IDENTITY_FIELDS, MENUS, STAFF_ROLES, profile
from app.core.config import settings
from app.core.security import matches
from app.repositories import accounts

ACCOUNTS = {
    "student": "stu_zhangmingyu",
    "employee": "sales_chen",
    "team_leader": "teacher_lin",
    "manager": "manager_zhang",
    "admin": "admin",
}


def verify_context(db, token, required_permission, include_profile):
    user = accounts.session_user(db, token)
    if not user or user["role_code"] not in MENUS:
        return {
            "valid": False,
            "authorized": False,
            "identity": None,
            "basic_profile": {},
            "profile_summary": {},
            "visible_modules": [],
            "visible_menus": [],
            "capabilities": [],
        }

    context = profile(user)
    # 学生中心入口仅供客户端展示，保持跨服务 verify-context 契约不变。
    context.pop("can_enter_student_center")
    identity = {key: context.pop(key) for key in IDENTITY_FIELDS}
    summary = {}
    if include_profile:
        if identity["role_code"] == "student":
            summary = accounts.student_summary(db, identity["student_id"])
        elif identity["role_code"] in STAFF_ROLES:
            summary = {k: identity[k] for k in ("department", "role_code")}
    return {
        "valid": True,
        "authorized": required_permission is None
        or required_permission in context["capabilities"],
        "identity": identity,
        "profile_summary": summary,
        **context,
    }


def issue(db, user, channel):
    result = profile(user)
    token = secrets.token_urlsafe(32)
    accounts.save_session(db, token, user, channel)
    return {**result, "session_token": token}


def switch(db, role):
    if not settings.demo_enabled:
        raise HTTPException(403, "未启用演示登录")
    user = accounts.find_account(db, username=ACCOUNTS[role])
    if not user or user["role_code"] != role:
        raise HTTPException(404, "演示账号未初始化")
    return issue(db, user, "demo_switch")


def send_sms(db, phone, scene="login"):
    if not (settings.demo_enabled and settings.sms_test_code):
        raise HTTPException(503, "未启用模拟验证码，请使用账号密码")
    if scene == "register":
        eligible = not accounts.phone_taken(db, phone)
        condition = "如尚未注册"
    else:
        eligible = accounts.find_account(db, phone=phone)
        condition = "如已注册"
    if eligible:
        accounts.save_code(db, phone, settings.sms_test_code, scene)
    return {
        "message": f"{condition}，验证码已模拟发送到 {phone[:3]}****{phone[-4:]}，5 分钟内有效"
    }


def login(db, data):
    user = accounts.find_account(db, phone=data.phone, username=data.username)
    if data.phone:
        valid = settings.demo_enabled and accounts.consume_code(
            db, data.phone, data.code
        )
    else:
        valid = user and matches(data.password, user["password_hash"])
    if not user or not valid:
        raise HTTPException(401, "账号、密码或验证码无效")
    if data.portal_scope == "portal" and user["role_code"] in STAFF_ROLES:
        raise HTTPException(403, "教职工账号请前往内部员工工作台登录")
    if data.portal_scope == "workbench" and user["role_code"] not in STAFF_ROLES:
        raise HTTPException(403, "非内部员工账号，请前往官网入口登录")
    return issue(db, user, data.login_channel)
