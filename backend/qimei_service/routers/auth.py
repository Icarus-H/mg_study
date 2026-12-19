"""登录与当前用户信息（本地演示：dev-login 按用户名签发 token）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from config import settings
from db import get_db
from deps import AuthUser, get_current_user
from exceptions import ApiError, ok
from models import StudentInfo, SysRole, SysUser
from security import create_token

router = APIRouter(prefix="/auth", tags=["auth"])


class DevLoginRequest(BaseModel):
    username: str


@router.post("/dev-login")
def dev_login(body: DevLoginRequest, db: Session = Depends(get_db)):
    if not settings.dev_login_enabled:
        raise ApiError("本地演示登录已关闭，请通过统一认证网关登录", code=4001, http_status=403)
    username = (body.username or "").strip()
    user = db.scalar(select(SysUser).where(SysUser.username == username))
    if user is None:
        raise ApiError("用户不存在", code=4001, http_status=404)
    if getattr(user, "status", "normal") != "normal":
        raise ApiError("账号已停用", code=4001, http_status=403)
    role = db.get(SysRole, user.role_id) if user.role_id else None
    student = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
    token = create_token(user.id)
    return ok(
        {
            "token": token,
            "token_type": "Bearer",
            "user": {
                "id": user.id,
                "username": user.username,
                "real_name": user.real_name,
                "user_type": user.user_type,
                "role_code": role.role_code if role else "",
                "role_name": role.role_name if role else "",
                "department": user.department,
                "contact_info": user.contact_info,
            },
            "student_id": student.id if student else None,
        }
    )


@router.get("/me")
def me(user: AuthUser = Depends(get_current_user), db: Session = Depends(get_db)):
    student = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
    data = user.brief()
    data["student_id"] = student.id if student else None
    data["student"] = (
        {
            "id": student.id,
            "student_no": student.student_no,
            "school": student.school,
            "major": student.major,
            "grade": student.grade,
            "abroad_country": student.abroad_country,
            "class_teacher_id": student.class_teacher_id,
        }
        if student
        else None
    )
    return ok(data)


@router.get("/staff")
def staff_list(user: AuthUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """工作人员列表（用于顾问交接选择接收人；仅工作人员可见）。"""
    if not getattr(user, "is_staff", False):
        raise ApiError("仅工作人员可访问该接口", code=4001, http_status=403)
    rows = db.scalars(
        select(SysUser).where(SysUser.user_type.in_(["employee", "admin"])).order_by(SysUser.id)
    ).all()
    items = []
    for u in rows:
        role = db.get(SysRole, u.role_id) if u.role_id else None
        if role is not None and role.role_code in ("parent", "guardian", "guardian_parent"):
            continue
        items.append(
            {
                "id": u.id,
                "username": u.username,
                "real_name": u.real_name,
                "user_type": u.user_type,
                "role_code": role.role_code if role else "",
                "role_name": role.role_name if role else "",
                "department": u.department,
            }
        )
    return ok({"items": items, "total": len(items)})
