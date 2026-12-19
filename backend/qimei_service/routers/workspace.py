"""五大痛点 P0：申请中心 / 数字档案 / 团队协作 / 任务 / 材料 / 邮箱摘要 / 沟通纪要 / 交接 / 审计。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from sqlalchemy.orm import Session

from db import get_db
from deps import AuthUser, get_current_user, require_non_guardian
from exceptions import ok
from services import workspace_service, student_events

router = APIRouter(prefix="/workspace", tags=["workspace"])


# ---------------- 学生档案 ----------------
@router.get("/profile")
def get_profile(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.get_profile(db, user, student_id))


@router.put("/profile")
def upsert_profile(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.upsert_profile(db, user, body.get("student_id"), body))


@router.post("/profile/confirm")
def confirm_profile(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.confirm_profile(db, user, student_id))


# ---------------- 服务团队 ----------------
@router.get("/team")
def list_team(
    student_id: int | None = None,
    include_inactive: bool = False,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_team(db, user, student_id, include_inactive))


@router.post("/team")
def add_team_member(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.add_team_member(db, user, body))


@router.delete("/team/{member_id}")
def remove_team_member(
    member_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.remove_team_member(db, user, member_id))


# ---------------- 申请中心 ----------------
@router.get("/applications")
def list_applications(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_applications(db, user, student_id))


@router.get("/applications/{application_id}")
def get_application(
    application_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.get_application(db, user, application_id))


@router.post("/applications")
def create_application(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.create_application(db, user, body))


@router.put("/applications/{application_id}")
def update_application(
    application_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.update_application(db, user, application_id, body))


# ---------------- 任务 ----------------
@router.get("/tasks")
def list_tasks(
    student_id: int | None = None,
    application_id: int | None = None,
    status: str | None = None,
    owner_id: int | None = None,
    mine: bool = False,
    overdue: bool = False,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    filters = {
        "student_id": student_id,
        "application_id": application_id,
        "status": status,
        "owner_id": owner_id,
        "mine": mine,
        "overdue": overdue,
    }
    return ok(workspace_service.list_tasks(db, user, {k: v for k, v in filters.items() if v not in (None, False, "")}))


@router.post("/tasks")
def create_task(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.create_task(db, user, body))


@router.put("/tasks/{task_id}")
def update_task(
    task_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.update_task(db, user, task_id, body))


# ---------------- 材料版本库 ----------------
@router.get("/materials")
def list_materials(
    student_id: int | None = None,
    application_id: int | None = None,
    current_only: bool = True,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_materials(db, user, student_id, application_id, current_only))


@router.post("/materials")
def create_material(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.create_material(db, user, body))


@router.post("/materials/{material_id}/verify")
def verify_material(
    material_id: int,
    body: dict = Body(default={}),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.verify_material(db, user, material_id, body))


# ---------------- 申请邮箱授权与邮件摘要 ----------------
@router.get("/email-auths")
def list_email_auths(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_email_auths(db, user, student_id))


@router.post("/email-auths")
def create_email_auth(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.create_email_auth(db, user, body))


@router.put("/email-auths/{auth_id}")
def update_email_auth(
    auth_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.update_email_auth(db, user, auth_id, body))


@router.get("/email-digests")
def list_email_digests(
    student_id: int | None = None,
    application_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_email_digests(db, user, student_id, application_id))


@router.post("/email-digests")
def create_email_digest(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.create_email_digest(db, user, body))


@router.post("/email-digests/{digest_id}/ack")
def ack_email_digest(
    digest_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.ack_email_digest(db, user, digest_id))


# ---------------- 沟通记录 / AI 纪要 ----------------
@router.get("/communications")
def list_communications(
    student_id: int | None = None,
    application_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_communications(db, user, student_id, application_id))


@router.post("/communications")
def create_communication(
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.create_communication(db, user, body))


@router.post("/communications/{record_id}/summary")
def communication_summary(
    record_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.generate_communication_summary(db, user, record_id))


@router.post("/communications/{record_id}/confirm-summary")
def confirm_communication_summary(
    record_id: int,
    body: dict = Body(default={}),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.confirm_communication_summary(db, user, record_id, body))


@router.post("/communications/{record_id}/extract-todos")
def extract_todos(
    record_id: int,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.extract_todos_to_tasks(db, user, record_id))


# ---------------- 操作日志 / 访问日志 / 档案汇总 ----------------
@router.get("/message-target")
def message_target(target: str, object_id: int, version: str, user: AuthUser = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    return ok(student_events.resolve(db,user,target,object_id,version))


@router.post("/tasks/{task_id}/complete")
def complete_task(task_id: int, body: dict, user: AuthUser = Depends(require_non_guardian), db: Session = Depends(get_db)):
    return ok(workspace_service.complete_own(db,user,task_id,body))


@router.post("/predeparture/{item_id}/complete")
def complete_predeparture(item_id: int, user: AuthUser = Depends(require_non_guardian), db: Session = Depends(get_db)):
    return ok(workspace_service.complete_own(db,user,item_id,{},departure=True))


@router.get("/logs")
def list_logs(
    student_id: int | None = None,
    limit: int = 100,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    if user.is_student:
        return ok(student_events.history(db,user,student_id,max(1,min(100,limit))))
    return ok(workspace_service.list_operation_logs(db, user, student_id, limit))


@router.get("/access-logs")
def list_access_logs(
    limit: int = 100,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_access_logs(db, user, limit))


@router.get("/archive")
def get_archive(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.get_archive(db, user, student_id))


@router.get("/ai-summary")
def ai_summary(
    student_id: int | None = None,
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.ai_archive_summary(db, user, student_id))


# ---------------- 监护人授权与可见范围 ----------------
@router.get("/guardians")
def list_guardians(
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.list_guardian_authorizations(db, user))


@router.post("/guardians/{auth_id}/scope")
def update_guardian_scope(
    auth_id: int,
    body: dict = Body(...),
    user: AuthUser = Depends(require_non_guardian),
    db: Session = Depends(get_db),
):
    return ok(workspace_service.update_guardian_scope(db, user, auth_id, body))
