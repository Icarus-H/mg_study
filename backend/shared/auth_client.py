"""供成员服务独立使用的同步鉴权客户端。"""

import logging
import os
from pathlib import Path

import httpx
from dotenv import dotenv_values
from fastapi import Header, HTTPException

_env = dotenv_values(Path(__file__).resolve().parents[2] / ".env", encoding="utf-8-sig")
logger = logging.getLogger(__name__)

# dev 分支可以只部署 shared 和 gateway，演示数据不依赖个人业务服务。
_users = {
    "mock_student": (5, "张明宇", "student", "新加坡2+2定向本科班"),
    "mock_teacher": (3, "林班主任", "team_leader", "教务与学生服务部"),
    "mock_employee": (4, "陈顾问", "employee", "双元制与新加坡项目组"),
    "mock_manager": (2, "张经理", "manager", "国际留学与市场销售部"),
    "mock_admin": (1, "系统管理员", "admin", "总经办"),
}
_view = ["leave.view", "feedback.view", "score.view", "assistant.chat"]
_teacher = [*_view, "leave.approve", "feedback.follow", "score.create", "score.edit"]
_capabilities = {
    "student": [
        *_view,
        "leave.create",
        "leave.cancel",
        "leave.return",
        "feedback.create",
        "feedback.supplement",
        "feedback.rate",
    ],
    "team_leader": _teacher,
    "employee": ["feedback.view", "feedback.follow", "assistant.chat"],
    "manager": [*_view, "feedback.escalated_follow"],
    "admin": [
        *_teacher,
        "leave.cancel",
        "leave.return",
        "feedback.escalated_follow",
        "feedback.supplement",
        "feedback.rate",
        "integration.manage",
    ],
}
_modules = {
    "student": ["leave", "feedback", "scores", "chat", "M4"],
    "employee": ["manage", "chat", "M3"],
    "team_leader": ["manage", "chat", "M3", "M5"],
    "manager": ["manage", "chat", "M1", "M3", "M5"],
    "admin": ["manage", "integration", "chat", "M1", "M2", "M3", "M4", "M5"],
}


def _mock_context(token, permission, include_profile):
    uid, name, role, department = _users.get(token, _users["mock_student"])
    logger.warning("[MOCK] 使用本地演示身份 role=%s", role)
    student = role == "student"
    user_type = role if role in ("student", "admin") else "employee"
    identity = {
        "user_id": uid,
        "student_id": 1 if student else None,
        "role_code": role,
        "real_name": name,
        "user_type": user_type,
        "department": department,
        "phone": "139****0001" if student else f"138****{uid:04d}",
    }
    menus = {
        "student": ["leave", "feedback", "scores", "assistant"],
        "employee": ["feedback_follow", "assistant"],
        "admin": ["enterprise", "integration", "assistant"],
    }
    if student:
        basic = {
            "student_no": "SG2026001",
            "school": "新加坡管理学院预科基地",
            "major": "国际商科",
            "grade": "2026级",
            "abroad_country": "新加坡",
            "class_teacher_name": "林班主任",
        }
        summary = {"application_stage": None, "upcoming_deadline_count": 0}
    else:
        basic = {"department": department, "user_type": user_type}
        summary = {"department": department, "role_code": role}
    capabilities = _capabilities[role].copy()
    return {
        "valid": True,
        "authorized": permission is None or permission in capabilities,
        "identity": identity,
        "basic_profile": basic,
        "profile_summary": summary if include_profile else {},
        "visible_modules": _modules[role].copy(),
        "visible_menus": menus.get(role, ["enterprise", "assistant"]),
        "capabilities": capabilities,
        "demo_enabled": True,
    }


def _remote_context(token, permission, include_profile):
    port = os.getenv("JUNQIN_PORT") or _env.get("JUNQIN_PORT") or "8001"
    response = httpx.post(
        f"http://127.0.0.1:{port}/api/junqin/auth/verify-context",
        json={
            "session_token": token,
            "required_permission": permission,
            "include_profile": include_profile,
        },
        timeout=3,
        trust_env=False,
    )
    if response.status_code in (401, 403):
        raise HTTPException(response.status_code, "身份或权限校验未通过")
    response.raise_for_status()
    result = response.json()
    if (
        not isinstance(result, dict)
        or result.get("code") != 0
        or not isinstance(result.get("data"), dict)
    ):
        raise HTTPException(503, "鉴权服务返回异常")
    return result["data"]


def verify_context(session_token, required_permission=None, include_profile=True):
    token = (session_token or "").strip()
    if not token:
        raise HTTPException(401, "请先登录")
    mock = (
        os.getenv("MOCK_BASE_SERVICES") or _env.get("MOCK_BASE_SERVICES") or "false"
    ).lower() == "true"
    if mock and token in _users:
        context = _mock_context(token, required_permission, include_profile)
    else:
        try:
            context = _remote_context(token, required_permission, include_profile)
        except httpx.TransportError as exc:
            if not mock:
                raise HTTPException(503, "鉴权服务不可用") from exc
            context = _mock_context(token, required_permission, include_profile)
        except (httpx.HTTPStatusError, ValueError) as exc:
            raise HTTPException(503, "鉴权服务返回异常") from exc
    if not context.get("valid"):
        raise HTTPException(401, "请重新登录")
    if not context.get("authorized"):
        raise HTTPException(403, "缺少所需权限")
    return context


def require_context(required_permission=None, include_profile=True):
    def dependency(x_session_token: str = Header(default="")):
        return verify_context(x_session_token, required_permission, include_profile)

    return dependency
