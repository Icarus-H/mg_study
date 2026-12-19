"""依赖注入与权限校验（学生数据隔离 + 统一身份接入）。"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from config import settings
from db import get_db
from exceptions import ApiError
from models import (
    ApplicationProgress,
    StudentGuardianAuthorization,
    StudentInfo,
    StudentTeamMember,
    SysRole,
    SysUser,
)
from security import decode_token
from utils import now

GUARDIAN_SCOPES = (
    "progress", "documents", "tasks", "materials", "applications",
    "communications", "offers", "predeparture", "fees",
)


@dataclass
class AuthUser:
    id: int
    username: str
    real_name: str
    user_type: str
    role_code: str
    role_name: str
    department: str | None = None
    contact_info: str | None = None

    @property
    def is_student(self) -> bool:
        return self.user_type == "student"

    @property
    def is_admin(self) -> bool:
        return self.user_type == "admin" or self.role_code == "admin"

    @property
    def is_guardian(self) -> bool:
        """监护人账号：role_code 为 parent/guardian，或非学生非工作人员账号。"""
        return self.role_code in ("parent", "guardian", "guardian_parent") or (
            not self.is_student and not self.is_staff
        )

    @property
    def is_staff(self) -> bool:
        if self.role_code in ("parent", "guardian", "guardian_parent"):
            return False
        return self.user_type in ("employee", "admin") or self.is_admin

    @property
    def is_manager(self) -> bool:
        return self.is_admin or self.role_code in ("admin", "manager", "director", "ceo")

    @property
    def is_teacher(self) -> bool:
        return self.is_staff and self.role_code in (
            "teacher", "team_leader", "counselor", "manager", "director", "admin",
        ) or self.is_admin

    def brief(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "real_name": self.real_name,
            "user_type": self.user_type,
            "role_code": self.role_code,
            "role_name": self.role_name,
            "department": self.department,
        }


def _load_user(db: Session, user_id: int) -> AuthUser:
    user = db.get(SysUser, user_id)
    if user is None:
        raise ApiError("用户不存在", code=4001, http_status=401)
    if user.status not in ("normal", "active"):
        raise ApiError("账号已停用", code=4001, http_status=403)
    role = db.get(SysRole, user.role_id) if user.role_id else None
    return AuthUser(
        id=user.id,
        username=user.username,
        real_name=user.real_name,
        user_type=user.user_type,
        role_code=role.role_code if role else "",
        role_name=role.role_name if role else "",
        department=user.department,
        contact_info=getattr(user, "contact_info", None),
    )


def _load_shared_user(request: Request, db: Session) -> AuthUser:
    """只接受统一认证已验证且与本地档案一致的身份，拒绝模拟回退。"""
    token = (request.headers.get("X-Session-Token") or "").strip()
    if not token or not settings.shared_auth_enabled:
        raise ApiError("统一登录不可用", code=4001, http_status=401)
    backend_dir = str(Path(__file__).resolve().parent.parent)
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    try:
        from shared.auth_client import verify_context
        ctx = verify_context(token, None, False)
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if status in (401, 403):
            raise ApiError("统一身份校验未通过", code=4001, http_status=status) from exc
        raise ApiError("统一认证服务暂不可用", code=4001, http_status=503) from exc
    if not isinstance(ctx, dict) or ctx.get("valid") is not True or ctx.get("demo_enabled"):
        raise ApiError("统一身份无效", code=4001, http_status=401)
    if ctx.get("authorized") is not True:
        raise ApiError("账号未获授权", code=4001, http_status=403)
    identity = ctx.get("identity")
    if not isinstance(identity, dict) or not str(identity.get("user_id", "")).isdecimal():
        raise ApiError("统一身份缺少用户编号", code=4001, http_status=401)
    user = _load_user(db, int(identity["user_id"]))
    if identity.get("user_type") and identity["user_type"] != user.user_type:
        raise ApiError("账号类型与统一身份不一致", code=4001, http_status=403)
    if identity.get("role_code") and user.role_code and identity["role_code"] != user.role_code:
        raise ApiError("账号角色与统一身份不一致", code=4001, http_status=403)
    if user.is_student:
        student = require_own_student(db, user)
        sid = identity.get("student_id")
        if sid is not None and str(sid) != str(student.id):
            raise ApiError("学生档案与统一身份不一致", code=4001, http_status=403)
    return user


def get_current_user(request: Request, db: Session = Depends(get_db)) -> AuthUser:
    auth = request.headers.getlist("authorization")
    shared = request.headers.getlist("x-session-token")
    if len(auth) + len(shared) != 1:
        raise ApiError("请使用一种有效登录凭证", code=4001, http_status=401)
    if shared:
        user = _load_shared_user(request, db)
    else:
        # 本服务签发的 Bearer 仅来自 dev-login。关闭演示时旧凭证一并失效。
        if not settings.dev_login_enabled or not auth[0].lower().startswith("bearer "):
            raise ApiError("请通过统一认证登录", code=4001, http_status=401)
        payload = decode_token(auth[0][7:].strip())
        try:
            uid = int(payload["sub"])
            request.state.demo_expires_at = int(payload["exp"])
        except (TypeError, ValueError, KeyError) as exc:
            raise ApiError("登录凭证无效", code=4001, http_status=401) from exc
        user = _load_user(db, uid)
    # 网关转发的编号只能校对身份，不作为独立的登录方式。
    forwarded = request.headers.getlist("x-user-id")
    if forwarded and forwarded != [str(user.id)]:
        raise ApiError("登录身份不一致", code=4001, http_status=403)
    return user


def require_staff(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_staff:
        raise ApiError("仅工作人员可访问该接口", code=4001, http_status=403)
    return user


def require_teacher(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_teacher:
        raise ApiError("仅班主任/管理老师可访问该接口", code=4001, http_status=403)
    return user


def require_manager(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_manager:
        raise ApiError("仅管理员/经理可访问该接口", code=4001, http_status=403)
    return user


def require_upsell_staff(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    """增值/线索模块：工作人员（含销售/顾问）可访问。"""
    if not user.is_staff:
        raise ApiError("仅工作人员可访问该接口", code=4001, http_status=403)
    return user


def require_staff_or_guardian(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    """工作人员或已授权监护人（监护人可访问的具体学生范围由 can_access_student 校验）。"""
    if not (user.is_staff or user.is_guardian):
        raise ApiError("仅工作人员或监护人可访问该接口", code=4001, http_status=403)
    return user


def require_non_guardian(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    """监护人仅可访问申请进度追踪与文书确认，其它学生信息接口一律拒绝。"""
    if user.is_guardian:
        raise ApiError("监护人账号仅可查看申请进度与文书确认", code=4001, http_status=403)
    return user


def get_student_by_user(db: Session, user_id: int) -> StudentInfo | None:
    return db.scalar(select(StudentInfo).where(StudentInfo.user_id == user_id))


def require_student_user(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    """FastAPI 依赖：仅学生本人可访问（具体学生档案在端点内用 require_own_student 校验）。"""
    if not user.is_student:
        raise ApiError("仅学生本人可访问该接口", code=4001, http_status=403)
    return user


def require_own_student(db: Session, user: AuthUser) -> StudentInfo:
    student = get_student_by_user(db, user.id)
    if student is None:
        raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
    return student


def guardian_state(row: StudentGuardianAuthorization, current=None) -> str:
    if row.status != "active":
        return "revoked"
    if row.expires_at is not None and row.expires_at <= (current or now()):
        return "expired"
    if row.visible_scopes is None:
        return "unconfigured"
    if row.visible_scopes == []:
        return "cleared"
    return "active" if guardian_scopes(row, current) else "unconfigured"


def guardian_scopes(row: StudentGuardianAuthorization | None, current=None) -> list[str]:
    """只承认显式配置的有效范围。旧记录缺省、空数组和异常格式均不授予权限。"""
    if row is None or row.status != "active":
        return []
    if row.expires_at is not None and row.expires_at <= (current or now()):
        return []
    scopes = row.visible_scopes
    if not isinstance(scopes, list):
        return []
    return [scope for scope in GUARDIAN_SCOPES if scope in scopes]


def can_confirm_documents(row: StudentGuardianAuthorization | None, current=None) -> bool:
    return bool(row and row.scope == "read_confirm" and "documents" in guardian_scopes(row, current))


def get_active_guardian_authorization(
    db: Session, user_id: int, student_id: int
) -> StudentGuardianAuthorization | None:
    row = db.scalar(select(StudentGuardianAuthorization).where(
        StudentGuardianAuthorization.student_id == student_id,
        StudentGuardianAuthorization.guardian_user_id == user_id,
    ).order_by(StudentGuardianAuthorization.id.desc()).limit(1))
    return row if guardian_scopes(row) and is_guardian_account(db, user_id) else None


def has_guardian_authorization(db: Session, user_id: int, student_id: int) -> bool:
    return get_active_guardian_authorization(db, user_id, student_id) is not None


def get_guardian_scopes(db: Session, user_id: int, student_id: int) -> list[str]:
    return guardian_scopes(get_active_guardian_authorization(db, user_id, student_id))


def guardian_accounts(db: Session, user_id: int) -> dict[int, StudentGuardianAuthorization]:
    """每对关系只取最新记录，不能让撤销或过期的授权回退到旧记录。"""
    if not is_guardian_account(db, user_id):
        return {}
    rows = db.scalars(select(StudentGuardianAuthorization).where(
        StudentGuardianAuthorization.guardian_user_id == user_id,
    ).order_by(StudentGuardianAuthorization.id.desc()))
    latest = {}
    for row in rows:
        latest.setdefault(row.student_id, row)
    return latest


def guardian_student_ids(db: Session, user_id: int, scope: str) -> list[int]:
    return [sid for sid, row in guardian_accounts(db, user_id).items() if scope in guardian_scopes(row)]


def is_guardian_account(db: Session, user_id: int) -> bool:
    account = db.get(SysUser, user_id)
    if not account or account.user_type == "student" or account.status not in ("normal", "active"):
        return False
    return _load_user(db, user_id).is_guardian


def can_access_student(db: Session, user: AuthUser, student: StudentInfo) -> bool:
    if user.is_student:
        return False
    if user.is_guardian:
        return has_guardian_authorization(db, user.id, student.id)
    if user.is_manager or user.is_admin:
        return True
    if student.class_teacher_id and student.class_teacher_id == user.id:
        return True
    handled = db.scalar(
        select(ApplicationProgress.id).where(
            ApplicationProgress.student_id == student.id,
            ApplicationProgress.handler_id == user.id,
        ).limit(1)
    )
    if handled is not None:
        return True
    if user.is_staff:
        team = db.scalar(
            select(StudentTeamMember.id).where(
                StudentTeamMember.student_id == student.id,
                StudentTeamMember.user_id == user.id,
                StudentTeamMember.status == "active",
            ).limit(1)
        )
        if team is not None:
            return True
    return False


def accessible_student_ids(db: Session, user: AuthUser) -> list[int]:
    students = db.scalars(select(StudentInfo).order_by(StudentInfo.id)).all()
    return [s.id for s in students if can_access_student(db, user, s)]


def require_student_access(db: Session, user: AuthUser, student: StudentInfo) -> None:
    if student.user_id == user.id:
        return
    if can_access_student(db, user, student):
        return
    raise ApiError("无权访问该学生数据", code=4001, http_status=403)


def resolve_student(db: Session, user: AuthUser, student_id: int | None = None) -> StudentInfo:
    """学生角色只能访问自己；工作人员可指定 student_id（带权限校验）。"""
    if user.is_student:
        if student_id is not None and student_id != (get_student_by_user(db, user.id) or StudentInfo(id=-1)).id:
            raise ApiError("学生仅可访问本人数据", code=4001, http_status=403)
        return require_own_student(db, user)
    if student_id is None:
        raise ApiError("缺少 student_id", code=4001, http_status=400)
    student = db.get(StudentInfo, student_id)
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    require_student_access(db, user, student)
    return student


def require_student_self_or_staff_for_student_id(
    db: Session, user: AuthUser, student_id: int
) -> StudentInfo:
    student = db.get(StudentInfo, student_id)
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    require_student_access(db, user, student)
    return student
