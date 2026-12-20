"""后台管理中心路由：情绪记录、情绪知识库、推送内容、政策/视频、人工转接、监护人授权。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from db import get_db
from deps import (
    GUARDIAN_SCOPES, AuthUser, can_confirm_documents, get_active_guardian_authorization,
    get_current_user, guardian_accounts, guardian_scopes, require_manager, require_staff, require_teacher,
)
from exceptions import ApiError, ok
from models import (
    StudentInfo,
    StudentPsychAlert,
    StudentPsychProfile,
    StudentPsychRecord,
    SysUser,
)
from services import (
    academic_service,
    chat_service,
    complaint_service,
    document_ai_service,
    fee_service,
    life_service,
    lifecycle_service,
    notification_service,
    ops_service,
    progress_service,
    psych_service,
    recall_service,
    workspace_service,
)

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/notification-events")
def notification_events(
    status: str | None = None, before_id: int | None = None, event_id: int | None = None,
    user: AuthUser = Depends(require_manager), db: Session = Depends(get_db),
):
    return ok(notification_service.list_events(db, user, status=status, before_id=before_id, event_id=event_id))


@router.post("/notification-events/{event_id}/reconcile")
def reconcile_notification(
    event_id: int, body: dict = Body(...), user: AuthUser = Depends(require_manager), db: Session = Depends(get_db),
):
    return ok(notification_service.reconcile(
        db, user, event_id, attempt=body.get("attempt"), outcome=body.get("outcome"),
        reference=body.get("reference"), log_id=body.get("log_id"),
    ))


@router.get("/silence-recalls")
def pending_recalls(user: AuthUser = Depends(require_staff), db: Session = Depends(get_db)):
    """仅本人当前负责、学生尚未回复的跟进。"""
    return ok({"items": recall_service.pending(db, user)})


@router.post("/silence-recalls/{event_id}/feedback")
def recall_feedback(event_id: int, body: dict[str, str], user: AuthUser = Depends(require_staff),
                    db: Session = Depends(get_db)):
    """顾问反馈 contacted / unreachable；负责人确认联系成功后关闭。"""
    return ok(recall_service.feedback(db, user, event_id, body.get("outcome", "")))


# ---------------- 总览 ----------------
@router.get("/overview")
def overview(user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    return ok({"overview": ops_service.ops_overview(db)})


@router.post("/seed-defaults")
def seed_defaults(user: AuthUser = Depends(require_manager), db: Session = Depends(get_db)):
    return ok(ops_service.seed_defaults(db))


# ---------------- 情绪记录（后台管理中心） ----------------
@router.get("/psych-records")
def psych_records(
    student_id: int | None = None,
    emotion_tag: str | None = None,
    emotion_degree: str | None = None,
    keyword: str | None = None,
    limit: int = 100,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(
        psych_service.list_emotion_records(
            db,
            user,
            student_id=student_id,
            emotion_tag=emotion_tag,
            emotion_degree=emotion_degree,
            keyword=keyword,
            limit=limit,
        )
    )


@router.get("/psych-records/statistics")
def psych_records_statistics(user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    return ok(psych_service.emotion_statistics(db, user))


# ---------------- 情绪知识库 ----------------
@router.get("/emotion-kb")
def list_kb(user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    items = ops_service.list_kb(db)
    return ok({"items": items, "total": len(items)})


@router.post("/emotion-kb")
def create_kb(
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(ops_service.create_kb(db, user, body))


@router.put("/emotion-kb/{kb_id}")
def update_kb(
    kb_id: int,
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(ops_service.update_kb(db, user, kb_id, body))


@router.delete("/emotion-kb/{kb_id}")
def delete_kb(kb_id: int, user: AuthUser = Depends(require_manager), db: Session = Depends(get_db)):
    return ok(ops_service.delete_kb(db, user, kb_id))


# ---------------- 推送内容库 ----------------
@router.get("/wellbeing-content")
def list_content(
    content_type: str | None = None,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = ops_service.list_content(db, content_type=content_type)
    return ok({"items": items, "total": len(items)})


@router.post("/wellbeing-content")
def create_content(
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(ops_service.create_content(db, user, body))


@router.put("/wellbeing-content/{content_id}")
def update_content(
    content_id: int,
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(ops_service.update_content(db, user, content_id, body))


@router.delete("/wellbeing-content/{content_id}")
def delete_content(
    content_id: int, user: AuthUser = Depends(require_manager), db: Session = Depends(get_db)
):
    return ok(ops_service.delete_content(db, user, content_id))


# ---------------- 升学政策库 ----------------
@router.get("/policies")
def list_policies(country: str | None = None, user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    items = life_service.list_policies(db, country=country)
    return ok({"items": items, "total": len(items)})


@router.post("/policies")
def create_policy(
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(life_service.create_policy(db, user, body))


@router.put("/policies/{policy_id}")
def update_policy(
    policy_id: int,
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(life_service.update_policy(db, user, policy_id, body))


@router.delete("/policies/{policy_id}")
def delete_policy(policy_id: int, user: AuthUser = Depends(require_manager), db: Session = Depends(get_db)):
    return ok(life_service.delete_policy(db, user, policy_id))


# ---------------- 国家宣传视频 ----------------
@router.get("/videos")
def list_videos(country: str | None = None, user: AuthUser = Depends(require_teacher), db: Session = Depends(get_db)):
    items = life_service.list_videos(db, country=country)
    return ok({"items": items, "total": len(items)})


@router.post("/videos")
def create_video(
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(life_service.create_video(db, user, body))


@router.put("/videos/{video_id}")
def update_video(
    video_id: int,
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(life_service.update_video(db, user, video_id, body))


@router.delete("/videos/{video_id}")
def delete_video(video_id: int, user: AuthUser = Depends(require_manager), db: Session = Depends(get_db)):
    return ok(life_service.delete_video(db, user, video_id))


# ---------------- 人工转接 ----------------
@router.get("/handovers")
def list_handovers(
    status: str | None = None,
    source_type: str | None = None,
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    items = psych_service.list_handovers(db, user, status=status, source_type=source_type)
    return ok({"items": items, "total": len(items)})


@router.post("/handovers/{handover_id}/close")
def close_handover(
    handover_id: int,
    body: dict[str, Any] = Body(default_factory=dict),
    user: AuthUser = Depends(require_staff),
    db: Session = Depends(get_db),
):
    return ok(psych_service.close_handover(db, user, handover_id, status=(body or {}).get("status", "closed")))


# ---------------- 学生提问知识缺口 / 回复反馈 ----------------
@router.get("/knowledge-gaps")
def list_knowledge_gaps(
    status: str | None = None,
    student_id: int | None = None,
    limit: int = 100,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = chat_service.list_knowledge_gaps(db, status=status, student_id=student_id, limit=limit)
    return ok({"items": items, "total": len(items)})


@router.post("/knowledge-gaps/{gap_id}/answer")
def answer_knowledge_gap(
    gap_id: int,
    body: dict[str, Any] = Body(default_factory=dict),
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(
        chat_service.answer_knowledge_gap(db, gap_id, str((body or {}).get("answer") or ""), user)
    )


@router.get("/chat-feedback")
def chat_feedback(
    rating: int | None = None,
    limit: int = 100,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = chat_service.list_chat_feedback(db, rating=rating, limit=limit)
    return ok({"items": items, "total": len(items)})


# ---------------- 智能助手投诉/反馈登记 ----------------
@router.get("/complaints")
def list_complaints(
    status: str | None = None,
    student_id: int | None = None,
    limit: int = 100,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = complaint_service.list_complaints(db, status=status, student_id=student_id, limit=limit)
    return ok({"items": items, "total": len(items)})


@router.post("/complaints/{complaint_id}/handle")
def handle_complaint(
    complaint_id: int,
    body: dict[str, Any] = Body(default_factory=dict),
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    return ok(
        complaint_service.handle_complaint(
            db, user, complaint_id,
            status=str((body or {}).get("status") or "handled"),
            note=(body or {}).get("note"),
        )
    )


# ---------------- 兴趣线索 ----------------
@router.get("/interests")
def list_interests(
    student_id: int | None = None,
    status: str | None = None,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = life_service.list_interests(db, user, student_id=student_id, status=status)
    return ok({"items": items, "total": len(items)})


# ---------------- 监护人授权 ----------------
@router.get("/guardians")
def list_guardians(
    student_id: int | None = None,
    user: AuthUser = Depends(require_teacher),
    db: Session = Depends(get_db),
):
    items = ops_service.list_guardians(db, student_id=student_id)
    return ok({"items": items, "total": len(items)})


@router.post("/guardians")
def create_guardian(
    body: dict[str, Any] = Body(...),
    user: AuthUser = Depends(require_manager),
    db: Session = Depends(get_db),
):
    return ok(ops_service.create_guardian(db, user, body))


@router.post("/guardians/{auth_id}/revoke")
def revoke_guardian(auth_id: int, user: AuthUser = Depends(require_manager), db: Session = Depends(get_db)):
    return ok(ops_service.revoke_guardian(db, user, auth_id))


# ============================================================
# 监护人只读访问（原 routers/guardian.py 合并进来）
# ============================================================
guardian_router = APIRouter(prefix="/guardian", tags=["guardian"])


def _authorized_student(db: Session, user: AuthUser, student_id: int) -> StudentInfo:
    if not user.is_guardian and not user.is_staff:
        raise ApiError("仅经授权的监护人或工作人员可访问", code=4001, http_status=403)
    if user.is_staff:
        student = db.get(StudentInfo, student_id)
        if student is None:
            raise ApiError("学生不存在", code=4001, http_status=404)
        from deps import can_access_student

        if not can_access_student(db, user, student):
            raise ApiError("无权访问该学生数据", code=4001, http_status=403)
        return student
    student = db.get(StudentInfo, student_id)
    if student is None:
        raise ApiError("学生不存在", code=4001, http_status=404)
    return student


@guardian_router.get("/children")
def my_children(user: AuthUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """监护人查看自己已获授权的学生列表（只读）。"""
    if not user.is_guardian:
        raise ApiError("仅监护人账号可访问", code=4001, http_status=403)
    items = []
    for row in guardian_accounts(db, user.id).values():
        if not guardian_scopes(row):
            continue
        student = db.get(StudentInfo, row.student_id)
        if student is None:
            continue
        st_user = db.get(SysUser, student.user_id)
        items.append(
            {
                "student_id": student.id,
                "student_name": st_user.real_name if st_user else "",
                "relation": row.relation,
                "abroad_country": student.abroad_country,
                "school": student.school,
                "major": student.major,
                "authorized_at": row.create_time.isoformat(sep=" ") if row.create_time else None,
                "expires_at": row.expires_at.isoformat(sep=" ") if row.expires_at else None,
            }
        )
    return ok({"items": items, "total": len(items)})


@guardian_router.get("/children/{student_id}/overview")
def child_overview(
    student_id: int,
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按监护人的有效范围返回数据，文书会签必须单独授权。"""
    row = get_active_guardian_authorization(db, user.id, student_id) if user.is_guardian else None
    if user.is_guardian and not row:
        raise ApiError("未获得该学生的有效授权", code=4001, http_status=403)
    student = _authorized_student(db, user, student_id)
    st_user = db.get(SysUser, student.user_id)
    scopes = list(GUARDIAN_SCOPES) if user.is_staff else guardian_scopes(row)
    may_sign = can_confirm_documents(row)
    data: dict[str, Any] = {
        "read_only": not may_sign,
        "can_confirm_documents": may_sign,
        "visible_scopes": scopes,
        "student": {
            "id": student.id,
            "name": st_user.real_name if st_user else "",
            "school": student.school,
            "major": student.major,
            "abroad_country": student.abroad_country,
        },
    }
    if "progress" in scopes:
        data["progress"] = [
            progress_service.progress_to_dict(db, p, guardian=user.is_guardian)
            for p in progress_service.list_student_progress(db, student)
        ]
    if "documents" in scopes:
        data["documents"] = progress_service.list_documents(
            db, user, student_id=student.id
        )["items"]
    if "tasks" in scopes:
        data["tasks"] = workspace_service.list_tasks(db, user, {"student_id": student.id}).get("items", [])
    if "materials" in scopes:
        data["materials"] = workspace_service.list_materials(db, user, student_id=student.id).get("items", [])
    if "applications" in scopes:
        data["applications"] = workspace_service.list_applications(db, user, student_id=student.id).get("items", [])
    if "communications" in scopes:
        data["communications"] = workspace_service.list_communications(db, user, student_id=student.id).get("items", [])
    if "offers" in scopes:
        data["offers"] = lifecycle_service.list_offers(db, user, student_id=student.id).get("items", [])
    if "predeparture" in scopes:
        data["predeparture"] = lifecycle_service.list_predeparture(db, user, student_id=student.id).get("items", [])
    if "fees" in scopes:
        data["fees"] = fee_service.fees_overview(db, student.id)
    return ok(data)


@router.get("/offer-changes")
def offer_changes_list(user=Depends(require_manager), db=Depends(get_db)):
    from services.offer_changes import history
    return ok({"items":history(db,user)})


@router.post("/offer-changes/{key}/review")
def review_offer_change(key: int, body: dict, user=Depends(require_manager), db=Depends(get_db)):
    from services.offer_changes import finish
    return ok(finish(db,user,key,body.get("action"),body))


@router.get("/community-actions")
def moderation_queue(user=Depends(require_manager), db=Depends(get_db)):
    from services.life_service import action_history
    return ok({"items":action_history(db,user)})


@router.post("/community-actions/{key}/review")
def review_community_action(key: int, body: dict, user=Depends(require_manager), db=Depends(get_db)):
    from services.life_service import review_action
    return ok(review_action(db,user,key,body))


@router.get("/recall-receipts")
def unresolved_recall_receipts(user=Depends(require_manager), db=Depends(get_db)):
    from services.recall_service import unresolved
    return ok({"items": unresolved(db, user)})


@router.post("/recall-receipts/{event_id}/reconcile")
def reconcile_recall_receipt(event_id: int, body: dict, user=Depends(require_manager), db=Depends(get_db)):
    from services.recall_service import reconcile
    return ok(reconcile(db, user, event_id, body))
