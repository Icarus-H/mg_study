import secrets

from fastapi import HTTPException

from app.core.auth import IDENTITY_FIELDS, MENUS, STAFF_ROLES, profile
from app.core.config import settings
from app.core.security import hash_password, matches
from app.repositories import accounts
from app.repositories import portal as portal_repo
from app.repositories.business import insert

ACCOUNTS = {
    "student": "stu_zhangmingyu",
    "employee": "sales_chen",
    "team_leader": "teacher_lin",
    "manager": "manager_zhang",
    "admin": "admin",
}


DEMO_IDENTITIES = {
    "portal": [
        {
            "role_code": "student",
            "label": "正式学生 · 张明宇",
            "hint": "体验学生中心与真实学业进度",
        },
        {
            "role_code": "prospect",
            "label": "注册潜客（演示）",
            "hint": "体验潜客咨询与学籍激活",
        },
    ],
    "workbench": [
        {"role_code": "admin", "label": "系统管理员", "hint": "全部管理与集成对账视角"},
        {
            "role_code": "manager",
            "label": "部门经理 · 张经理",
            "hint": "团队管理、请假审批与客户研判",
        },
        {
            "role_code": "team_leader",
            "label": "班主任 · 林班主任",
            "hint": "待办、助手与请假审批",
        },
        {
            "role_code": "employee",
            "label": "留学顾问 · 陈顾问",
            "hint": "日常待办与助手办理",
        },
    ],
}


def demo_options():
    enabled = bool(settings.demo_quick_login or settings.demo_enabled)
    return {
        "demo_enabled": settings.demo_enabled,
        "quick_login_enabled": enabled,
        "demo_identities": DEMO_IDENTITIES
        if enabled
        else {"portal": [], "workbench": []},
    }


def demo_prospect(db):
    user = accounts.find_account(db, username="demo_prospect")
    if user and user["role_code"] == "prospect":
        return user

    # 与官网注册串行化，拿锁后复查并发创建、转正及停用账号占用的用户名。
    role_id = portal_repo.lock_role(db, "prospect")
    index = 1
    while True:
        username = "demo_prospect" if index == 1 else f"demo_prospect_{index}"
        db.execute("SELECT id FROM sys_user WHERE username=%s", (username,))
        row = db.fetchone()
        if not row:
            break
        user = accounts.find_by_id(db, row["id"])
        if (
            user
            and user["role_code"] == "prospect"
            and (
                index == 1
                or (
                    user["real_name"] == "林演示"
                    and "13900009901" <= (user["phone"] or "") <= "13900009999"
                )
            )
        ):
            return user
        index += 1

    for number in range(1, 100):
        phone = f"139000099{number:02d}"
        if not accounts.phone_taken(db, phone):
            break
    else:
        raise HTTPException(503, "演示手机号已用尽")
    user_id = insert(
        db,
        "sys_user",
        {
            "username": username,
            "real_name": "林演示",
            "user_type": "student",
            "role_id": role_id,
            "phone": phone,
            "contact_info": phone,
            "password_hash": hash_password(secrets.token_urlsafe(18)),
        },
    )
    return accounts.find_by_id(db, user_id)


def demo_login(db, role_code, portal_scope):
    if not (settings.demo_quick_login or settings.demo_enabled):
        raise HTTPException(403, "未启用演示快捷登录")
    if portal_scope == "portal":
        if role_code not in ("student", "prospect"):
            raise HTTPException(403, "教职工账号请前往内部员工工作台登录")
    elif portal_scope != "workbench" or role_code not in STAFF_ROLES:
        raise HTTPException(403, "非内部员工账号，请前往官网入口登录")

    if role_code == "prospect":
        user = demo_prospect(db)
    else:
        user = accounts.find_account(db, username=ACCOUNTS[role_code])
    if not user or user["role_code"] != role_code:
        raise HTTPException(404, "演示账号未初始化")
    return issue(db, user, "demo_switch")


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


def logout(db, token):
    accounts.revoke_session(db, token)
    return {"revoked": True}
