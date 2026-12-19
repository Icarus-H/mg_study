from typing import Annotated

from fastapi import Depends, Header, HTTPException

from app.core.config import settings
from app.core.db import get_db
from app.repositories.accounts import session_user
from app.repositories.clean import clean

STAFF_ROLES = frozenset({"employee", "team_leader", "manager", "admin"})
MENUS = {
    "prospect": ["portal", "assistant"],
    "student": ["leave", "feedback", "scores", "assistant"],
    "team_leader": ["enterprise", "assistant"],
    "manager": ["enterprise", "assistant"],
    "employee": ["feedback_follow", "assistant"],
    "admin": ["enterprise", "integration", "assistant"],
}
VISIBLE_MODULES = {
    "prospect": ["portal", "chat", "M2"],
    "student": ["leave", "feedback", "scores", "chat", "M4"],
    "employee": ["manage", "chat", "M3"],
    "team_leader": ["manage", "chat", "M3", "M5"],
    "manager": ["manage", "chat", "M1", "M3", "M5"],
    "admin": ["manage", "integration", "chat", "M1", "M2", "M3", "M4", "M5"],
}

READ = ["leave.view", "feedback.view", "score.view", "assistant.chat"]
TEACHER = [*READ, "leave.approve", "feedback.follow", "score.create", "score.edit"]
CAPABILITIES = {
    "prospect": ["portal.view", "portal.activate_student", "assistant.chat"],
    "student": [
        *READ,
        "leave.create",
        "leave.cancel",
        "leave.return",
        "feedback.create",
        "feedback.supplement",
        "feedback.rate",
    ],
    "employee": ["feedback.view", "feedback.follow", "assistant.chat"],
    "team_leader": TEACHER,
    "manager": [*READ, "feedback.escalated_follow"],
    "admin": [
        *TEACHER,
        "leave.cancel",
        "leave.return",
        "feedback.escalated_follow",
        "feedback.supplement",
        "feedback.rate",
        "integration.manage",
    ],
}
IDENTITY_FIELDS = (
    "user_id",
    "student_id",
    "real_name",
    "role_code",
    "user_type",
    "department",
    "phone",
)
ACTION_PERMISSIONS = {
    "leave_list": {"leave.view"},
    "leave_create": {"leave.create"},
    "leave_preview": {"leave.approve"},
    "leave_cancel": {"leave.cancel"},
    "leave_return": {"leave.return"},
    "feedback_list": {"feedback.view"},
    "feedback_create": {"feedback.create"},
    "feedback_update": {"feedback.follow", "feedback.escalated_follow"},
    "feedback_supplement": {"feedback.supplement"},
    "feedback_rate": {"feedback.rate"},
    "score_list": {"score.view"},
    "score_create": {"score.create"},
    "score_preview": {"score.edit"},
}


def allowed_actions(capabilities):
    if "assistant.chat" not in capabilities:
        return []
    return ["help", "confirm", "cancel"] + [
        action
        for action, required in ACTION_PERMISSIONS.items()
        if not required.isdisjoint(capabilities)
    ]


def profile(user):
    if not user or user["role_code"] not in MENUS:
        raise HTTPException(401, "登录已失效，请重新登录")
    role = user["role_code"]
    return {
        **clean({field: user[field] for field in IDENTITY_FIELDS}),
        "basic_profile": clean(user["basic_profile"]),
        "visible_menus": MENUS[role],
        "visible_modules": VISIBLE_MODULES[role],
        "capabilities": CAPABILITIES[role],
        "can_enter_student_center": role == "student",
        "demo_enabled": settings.demo_enabled,
    }


def current_user(
    db: Annotated[object, Depends(get_db, scope="function")],
    x_session_token: str = Header(default=""),
):
    return profile(session_user(db, x_session_token))


def require(user, *roles):
    if user["role_code"] not in roles:
        raise HTTPException(403, "当前身份没有此操作权限")


def admin(user: Annotated[dict, Depends(current_user)]):
    require(user, "admin")
    return user
