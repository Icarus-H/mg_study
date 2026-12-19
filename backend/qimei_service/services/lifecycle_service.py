"""全生命周期顾问陪伴：阶段推进 / 阶段交付物与学生验收 / Offer 管理 / 入学准备 / 海外资源。"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from clients import notify_send
from deps import AuthUser, require_own_student, require_student_access
from exceptions import ApiError
from services.decision_service import claim, check_application
from models import (
    ApplicationProgress,
    StudentInfo,
    StudentLifecycle,
    StudentOffer,
    StudentOverseasResource,
    StudentPreDepartureItem,
    StudentStageDeliverable,
)
from utils import now, to_iso, today
from services.workspace_service import (
    _access,
    _notify,
    _notify_staff_team,
    _operation,
    _parse_date,
    _parse_dt,
    _require_staff_user,
    _resolve_student,
    _student_display_name,
    _student_user_id,
    _user_name,
)

LIFECYCLE_STAGES = {
    "planning": "规划定位",
    "background": "背景提升",
    "application_prep": "申请准备",
    "application_followup": "申请跟进",
    "pre_departure": "入学准备",
    "overseas_growth": "海外成长",
}
STAGE_ORDER = list(LIFECYCLE_STAGES.keys())
DELIVERABLE_STATUS = {"pending": "待交付", "delivered": "已交付待学生验收", "accepted": "学生已验收", "rejected": "学生已退回"}
OFFER_RESULTS = {"interview": "面试", "offer": "录取", "conditional": "有条件录取", "waitlist": "候补", "reject": "未录取"}
OFFER_STATUS = {"pending": "待决定", "accepted": "已接受", "declined": "已拒绝"}
PREDEPARTURE_CATEGORIES = {
    "visa": "签证", "accommodation": "住宿", "flight": "机票", "insurance": "保险",
    "registration": "报到注册", "health": "体检/疫苗", "other": "其他",
}
PREDEPARTURE_STATUS = {"cancelled":"已取消","pending": "待办", "in_progress": "办理中", "done": "已完成"}
RESOURCE_CATEGORIES = {
    "community": "校友社区", "career": "求职/实习", "life": "生活服务", "study": "学习资源", "other": "其他",
}


def _infer_stage(db: Session, student_id: int) -> str:
    if db.scalar(select(ApplicationProgress.id).filter_by(student_id=student_id,stage="enrolled")):
        return "overseas_growth"
    offers = db.scalars(select(StudentOffer).where(StudentOffer.student_id == student_id)).all()
    if any(o.status == "accepted" for o in offers):
        return "pre_departure"
    progresses = db.scalars(select(ApplicationProgress).where(ApplicationProgress.student_id == student_id)).all()
    if progresses:
        if any(p.stage in ("offer_received", "visa_processing", "enrolled") for p in progresses):
            return "application_followup"
        return "application_prep"
    return "planning"


def get_lifecycle_row(db: Session, student_id: int) -> StudentLifecycle | None:
    return db.scalar(select(StudentLifecycle).where(StudentLifecycle.student_id == student_id))


def ensure_lifecycle(db: Session, student_id: int, user: AuthUser | None = None) -> StudentLifecycle:
    row = get_lifecycle_row(db, student_id)
    if row is None:
        row = StudentLifecycle(
            student_id=student_id,
            current_stage=_infer_stage(db, student_id),
            stage_started_at=now(),
            updated_by=user.id if user else None,
        )
        db.add(row)
        db.flush()
    return row


def lifecycle_to_dict(db: Session | None = None, row: StudentLifecycle | None = None) -> dict:
    if row is None:
        return {}
    return {
        "id": row.id,
        "student_id": row.student_id,
        "current_stage": row.current_stage,
        "current_stage_label": LIFECYCLE_STAGES.get(row.current_stage, row.current_stage),
        "stage_started_at": to_iso(row.stage_started_at),
        "notes": row.notes,
        "updated_by": row.updated_by,
        "update_time": to_iso(row.update_time),
        "stages": [{"code": c, "label": LIFECYCLE_STAGES[c]} for c in STAGE_ORDER],
    }


def get_lifecycle(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    row = ensure_lifecycle(db, student.id, user)
    _access(db, user, student.id, "lifecycle.view", "student_lifecycle")
    db.commit()
    data = lifecycle_to_dict(db,row)
    suggested = _infer_stage(db,student.id)
    enrolled = db.scalars(select(ApplicationProgress).filter_by(student_id=student.id,stage="enrolled")
                          .order_by(ApplicationProgress.id)).all()
    accepted = db.scalars(select(StudentOffer).filter_by(student_id=student.id,status="accepted")
                          .order_by(StudentOffer.id)).all()
    regions = {p.country for p in enrolled if p.country}
    regions.update(o.country for o in accepted if o.country and o.application_id in
                   {p.id for p in enrolled if not p.country})
    if not regions and not enrolled and student.abroad_country:
        regions.add(student.abroad_country)
    evidence = [{"type":"enrollment", "id":p.id, "country":p.country} for p in enrolled]
    evidence += [{"type":"accepted_offer","id":o.id,"country":o.country} for o in accepted]
    resources = []
    if "overseas_growth" in (row.current_stage,suggested):
        for country in sorted(regions):
            resources.extend(list_resources(db,country)["items"])
    data.update(suggested_stage=suggested, stage_count=len(STAGE_ORDER), stage_evidence=evidence,
                resource_regions=sorted(regions),
                stage_source="服务记录", stage_explanation=row.notes or "按已有申请、录取和入学记录推算，待核对")
    remaining = db.scalars(select(StudentPreDepartureItem).where(StudentPreDepartureItem.student_id==student.id,
                            StudentPreDepartureItem.status.not_in(("done","cancelled")))).all()
    return {"lifecycle":data, "student_id":student.id, "remaining":[predeparture_to_dict(r) for r in remaining],
            "resources":resources,
            "resource_status":"available" if resources else "region_required" if not regions else "empty"}


def update_lifecycle(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    row = ensure_lifecycle(db, student.id, user)
    if data.get("current_stage"):
        stage = str(data["current_stage"])
        if stage not in LIFECYCLE_STAGES:
            raise ApiError("生命周期阶段不合法", code=4001, http_status=400)
        if stage != row.current_stage:
            if not str(data.get("notes") or "").strip():
                raise ApiError("请提供阶段变更的依据和说明",http_status=400)
            old = row.current_stage
            row.current_stage = stage
            row.stage_started_at = now()
            _operation(db, user, student.id, "student_lifecycle", row.id, "stage_change", f"{old} -> {stage} {data['notes']}")
            sid = _student_user_id(db, student.id)
            _notify(db, sid, "lifecycle_stage", "服务阶段更新", f"当前阶段：{LIFECYCLE_STAGES.get(stage, stage)}", related_id=row.id)
    if "notes" in data:
        row.notes = data.get("notes")
    row.updated_by = user.id
    db.commit()
    db.refresh(row)
    return {"lifecycle": lifecycle_to_dict(db, row)}


# ---------------- 阶段交付物 ----------------
def deliverable_to_dict(row: StudentStageDeliverable) -> dict:
    return {
        "revision": row.revision,
        "id": row.id,
        "student_id": row.student_id,
        "stage": row.stage,
        "stage_label": LIFECYCLE_STAGES.get(row.stage, row.stage),
        "title": row.title,
        "description": row.description,
        "acceptance_criteria": row.acceptance_criteria,
        "status": row.status,
        "status_label": DELIVERABLE_STATUS.get(row.status, row.status),
        "delivered_by": row.delivered_by,
        "delivered_at": to_iso(row.delivered_at),
        "accepted_by_student": bool(row.accepted_by_student),
        "accepted_at": to_iso(row.accepted_at),
        "reject_reason": row.reject_reason,
        "evidence_url": row.evidence_url,
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }


def list_deliverables(db: Session, user: AuthUser, student_id: int | None = None, stage: str | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentStageDeliverable).where(StudentStageDeliverable.student_id == student.id)
    if stage:
        q = q.where(StudentStageDeliverable.stage == stage)
    rows = db.scalars(q.order_by(StudentStageDeliverable.id.desc()).limit(200)).all()
    _access(db, user, student.id, "deliverables.view", "student_stage_deliverable")
    db.commit()
    return {"student_id": student.id, "items": [deliverable_to_dict(r) for r in rows]}


def create_deliverable(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    title = str(data.get("title") or "").strip()
    if not title:
        raise ApiError("缺交付物标题", code=4001, http_status=400)
    stage = str(data.get("stage") or "planning")
    if stage not in LIFECYCLE_STAGES:
        raise ApiError("阶段不合法", code=4001, http_status=400)
    row = StudentStageDeliverable(
        student_id=student.id, stage=stage, title=title,
        description=data.get("description"), acceptance_criteria=data.get("acceptance_criteria"),
        status="pending", evidence_url=data.get("evidence_url"),
    )
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_stage_deliverable", row.id, "create", title)
    db.commit()
    db.refresh(row)
    return {"deliverable": deliverable_to_dict(row)}


def _get_deliverable(db: Session, deliverable_id: int) -> StudentStageDeliverable:
    row = db.get(StudentStageDeliverable, deliverable_id)
    if row is None:
        raise ApiError("交付物不存在", code=4001, http_status=404)
    return row


def deliver(db: Session, user: AuthUser, deliverable_id: int, data: dict | None = None) -> dict:
    _require_staff_user(user)
    row = _get_deliverable(db, deliverable_id)
    student = require_student_access(db, user, db.get(StudentInfo, row.student_id)) or db.get(StudentInfo, row.student_id)
    data = data or {}
    if row.status == "delivered":
        return {"deliverable": deliverable_to_dict(row)}
    if row.status not in ("pending", "rejected"):
        raise ApiError("当前状态无法再次交付", http_status=409)
    claim(db, row, data, required=False)
    row.status = "delivered"
    row.delivered_by = user.id
    row.delivered_at = now()
    if "evidence_url" in data:
        row.evidence_url = data.get("evidence_url")
    _operation(db, user, row.student_id, "student_stage_deliverable", row.id, "deliver")
    sid = _student_user_id(db, row.student_id)
    _notify(db, sid, "deliverable_ready", "阶段交付物待验收", f"{row.title} 已交付，请验收。", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"deliverable": deliverable_to_dict(row)}


def accept_deliverable(db: Session, user: AuthUser, deliverable_id: int) -> dict:
    row = _get_deliverable(db, deliverable_id)
    student = require_own_student(db, user) if user.is_student else None
    if student is None or student.id != row.student_id:
        raise ApiError("仅学生本人可验收", code=4001, http_status=403)
    if row.status == "accepted":
        return {"deliverable": deliverable_to_dict(row)}
    if row.status != "delivered":
        raise ApiError("只有已交付的事项可以验收或退回", http_status=409)
    claim(db, row, {}, required=False)
    row.accepted_by_student = 1
    row.accepted_at = now()
    row.status = "accepted"
    row.reject_reason = None
    _operation(db, user, row.student_id, "student_stage_deliverable", row.id, "accept")
    student_info = db.get(StudentInfo, row.student_id)
    _notify_staff_team(db, student_info, "学生已验收交付物", f"{row.title} 已通过验收", exclude_user_id=user.id)
    db.commit()
    db.refresh(row)
    return {"deliverable": deliverable_to_dict(row)}


def reject_deliverable(db: Session, user: AuthUser, deliverable_id: int, data: dict) -> dict:
    row = _get_deliverable(db, deliverable_id)
    student = require_own_student(db, user) if user.is_student else None
    if student is None or student.id != row.student_id:
        raise ApiError("仅学生本人可退回验收", code=4001, http_status=403)
    reason = str((data or {}).get("reject_reason") or "").strip()
    if not reason:
        raise ApiError("请填写退回原因", code=4001, http_status=400)
    if row.status == "rejected" and row.reject_reason == reason:
        return {"deliverable": deliverable_to_dict(row)}
    if row.status != "delivered":
        raise ApiError("只有已交付的事项可以验收或退回", http_status=409)
    claim(db, row, data, required=False)
    row.accepted_by_student = 0
    row.status = "rejected"
    row.reject_reason = reason
    _operation(db, user, row.student_id, "student_stage_deliverable", row.id, "reject", reason)
    student_info = db.get(StudentInfo, row.student_id)
    _notify_staff_team(db, student_info, "交付物被学生退回", f"{row.title}：{reason}", exclude_user_id=user.id)
    db.commit()
    db.refresh(row)
    return {"deliverable": deliverable_to_dict(row)}


# ---------------- Offer 管理 ----------------
def _decidable(row):
    return (row.status == "pending" and row.result_type in ("offer", "conditional")
            and (not row.acceptance_deadline or row.acceptance_deadline >= today()))


def offer_to_dict(row: StudentOffer) -> dict:
    return {
        "revision": row.revision,
        "actions": ["accept", "decline"] if _decidable(row) else [],
        "change_request_path": f"/api/qimei/lifecycle/offers/{row.id}/changes"
            if row.status in ("accepted","declined") else None,
        "id": row.id,
        "student_id": row.student_id,
        "application_id": row.application_id,
        "school": row.school,
        "program": row.program,
        "country": row.country,
        "result_type": row.result_type,
        "result_type_label": OFFER_RESULTS.get(row.result_type, row.result_type),
        "scholarship": row.scholarship,
        "deposit_amount": float(row.deposit_amount) if row.deposit_amount is not None else None,
        "deposit_deadline": to_iso(row.deposit_deadline),
        "acceptance_deadline": to_iso(row.acceptance_deadline),
        "status": row.status,
        "status_label": OFFER_STATUS.get(row.status, row.status),
        "offer_url": row.offer_url,
        "notes": row.notes,
        "received_at": to_iso(row.received_at),
        "decided_at": to_iso(row.decided_at),
        "decided_by": row.decided_by,
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }


def list_offers(db: Session, user: AuthUser, student_id: int | None = None, application_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    q = select(StudentOffer).where(StudentOffer.student_id == student.id)
    if application_id:
        q = q.where(StudentOffer.application_id == application_id)
    rows = db.scalars(q.order_by(StudentOffer.id.desc()).limit(100)).all()
    _access(db, user, student.id, "offers.view", "student_offer")
    db.commit()
    return {"student_id": student.id, "items": [offer_to_dict(r) for r in rows]}


def create_offer(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    school = str(data.get("school") or "").strip()
    if not school:
        raise ApiError("缺学校名称", code=4001, http_status=400)
    check_application(db, student.id, data.get("application_id"))
    if data.get("result_type", "offer") not in OFFER_RESULTS:
        raise ApiError("录取结果类型无效", http_status=400)
    row = StudentOffer(
        student_id=student.id, application_id=data.get("application_id"), school=school,
        program=data.get("program"), country=data.get("country"),
        result_type=str(data.get("result_type") or "offer"), scholarship=data.get("scholarship"),
        deposit_amount=float(data["deposit_amount"]) if data.get("deposit_amount") not in (None, "") else None,
        deposit_deadline=_parse_date(data.get("deposit_deadline")),
        acceptance_deadline=_parse_date(data.get("acceptance_deadline")),
        status="pending", offer_url=data.get("offer_url"), notes=data.get("notes"),
        received_at=_parse_date(data.get("received_at")) or today(),
    )
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_offer", row.id, "create", school)
    sid = _student_user_id(db, student.id)
    _notify(db, sid, "offer_received", "收到新的录取/结果", f"{row.school} {row.program or ''}：{OFFER_RESULTS.get(row.result_type, row.result_type)}", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"offer": offer_to_dict(row)}


def _get_offer(db: Session, offer_id: int) -> StudentOffer:
    row = db.get(StudentOffer, offer_id)
    if row is None:
        raise ApiError("Offer 记录不存在", code=4001, http_status=404)
    return row


def update_offer(db: Session, user: AuthUser, offer_id: int, data: dict) -> dict:
    _require_staff_user(user)
    row = _get_offer(db, offer_id)
    student = db.get(StudentInfo, row.student_id)
    require_student_access(db, user, student)
    if row.status != "pending" or data.get("result_type", row.result_type) not in OFFER_RESULTS:
        raise ApiError("决定后不可覆盖录取结果，变更请联系顾问", http_status=409)
    check_application(db, student.id, data.get("application_id"))
    claim(db, row, data)
    for field in ["application_id", "school", "program", "country", "result_type", "scholarship", "offer_url", "notes"]:
        if field in data:
            setattr(row, field, data[field])
    for field in ["deposit_amount"]:
        if field in data:
            setattr(row, field, float(data[field]) if data[field] not in (None, "") else None)
    for field in ["deposit_deadline", "acceptance_deadline", "received_at"]:
        if field in data:
            setattr(row, field, _parse_date(data[field]))
    _operation(db, user, row.student_id, "student_offer", row.id, "update")
    db.commit()
    db.refresh(row)
    return {"offer": offer_to_dict(row)}


def sync_offer_tasks(db, row):
    source = f"offer:{row.id}"
    tasks = db.scalars(select(StudentPreDepartureItem).filter_by(
        student_id=row.student_id, source=source).with_for_update()).all()
    for task in tasks:
        if row.status == "declined" and task.status in ("pending", "in_progress"):
            task.status = "cancelled"
        elif row.status == "accepted" and task.status == "cancelled":
            task.status = "pending"
    if row.status == "accepted":
        for category, title in (("visa", "核实入境要求"), ("accommodation", "安排住宿"), ("registration", "核实报到材料")):
            if not any(t.category == category for t in tasks):
                db.add(StudentPreDepartureItem(student_id=row.student_id, category=category,
                                              title=f"{row.school} · {title}"[:255], source=source))


def decide_offer(db: Session, user: AuthUser, offer_id: int, data: dict) -> dict:
    row = _get_offer(db, offer_id)
    student = require_own_student(db, user) if user.is_student else None
    if student is None or student.id != row.student_id:
        raise ApiError("仅学生本人可决定是否接受 Offer", code=4001, http_status=403)
    decision = str((data or {}).get("status") or data.get("decision") or "")
    decision = {"accept": "accepted", "decline": "declined"}.get(decision, decision)
    if decision not in ("accepted", "declined"):
        raise ApiError("决定只能为 accepted 或 declined", code=4001, http_status=400)
    if row.status == decision:
        return {"offer": offer_to_dict(row)}
    if not _decidable(row):
        raise ApiError("非录取、已截止或已有决定，变更请联系顾问核实", http_status=409)
    claim(db, row, data, required=row.revision > 1)
    row.status = decision
    if decision == "accepted":
        # 与决定处于同一事务，任一条创建失败均可整单重试。
        sync_offer_tasks(db, row)
        db.flush()
    row.decided_at = now()
    row.decided_by = user.id
    _operation(db, user, row.student_id, "student_offer", row.id, decision)
    student_info = db.get(StudentInfo, row.student_id)
    _notify_staff_team(db, student_info, "学生已决定 Offer", f"{row.school} {row.program or ''}：{OFFER_STATUS.get(decision)}", exclude_user_id=user.id)
    db.commit()
    db.refresh(row)
    return {"offer": offer_to_dict(row)}


# ---------------- 入学准备 ----------------
def predeparture_to_dict(row: StudentPreDepartureItem) -> dict:
    return {
        "id": row.id,
        "student_id": row.student_id,
        "category": row.category,
        "category_label": PREDEPARTURE_CATEGORIES.get(row.category, row.category),
        "title": row.title,
        "description": row.description,
        "due_at": to_iso(row.due_at),
        "status": row.status,
        "status_label": PREDEPARTURE_STATUS.get(row.status, row.status),
        "completed_at": to_iso(row.completed_at),
        "provider": row.provider,
        "estimated_cost": float(row.estimated_cost) if row.estimated_cost is not None else None,
        "responsibility_note": row.responsibility_note,
        "is_third_party": bool(row.is_third_party),
        "document_url": row.document_url,
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }


def list_predeparture(db: Session, user: AuthUser, student_id: int | None = None) -> dict:
    student = _resolve_student(db, user, student_id)
    rows = db.scalars(select(StudentPreDepartureItem).where(StudentPreDepartureItem.student_id == student.id).order_by(StudentPreDepartureItem.id.desc()).limit(200)).all()
    _access(db, user, student.id, "predeparture.view", "student_pre_departure_item")
    db.commit()
    return {"student_id": student.id, "items": [predeparture_to_dict(r) for r in rows]}


def create_predeparture(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    student = _resolve_student(db, user, data.get("student_id"))
    title = str(data.get("title") or "").strip()
    if not title:
        raise ApiError("缺事项标题", code=4001, http_status=400)
    row = StudentPreDepartureItem(
        student_id=student.id, category=str(data.get("category") or "other"), title=title,
        description=data.get("description"), due_at=_parse_date(data.get("due_at")),
        status="pending", provider=data.get("provider"),
        estimated_cost=float(data["estimated_cost"]) if data.get("estimated_cost") not in (None, "") else None,
        responsibility_note=data.get("responsibility_note"),
        is_third_party=int(bool(data.get("is_third_party"))), document_url=data.get("document_url"),
        source="manual",
    )
    db.add(row)
    db.flush()
    _operation(db, user, student.id, "student_pre_departure_item", row.id, "create", title)
    sid = _student_user_id(db, student.id)
    _notify(db, sid, "predeparture_item", "新增入学准备事项", f"{title}{' 截止 ' + to_iso(row.due_at) if row.due_at else ''}", related_id=row.id)
    db.commit()
    db.refresh(row)
    return {"item": predeparture_to_dict(row)}


def update_predeparture(db: Session, user: AuthUser, item_id: int, data: dict) -> dict:
    _require_staff_user(user)
    row = db.get(StudentPreDepartureItem, item_id)
    if row is None:
        raise ApiError("入学准备事项不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, row.student_id)
    require_student_access(db, user, student)
    for field in ["category", "title", "description", "status", "provider", "responsibility_note", "document_url"]:
        if field in data:
            setattr(row, field, data[field])
    if "due_at" in data:
        row.due_at = _parse_date(data.get("due_at"))
    if "estimated_cost" in data:
        row.estimated_cost = float(data["estimated_cost"]) if data.get("estimated_cost") not in (None, "") else None
    if "is_third_party" in data:
        row.is_third_party = int(bool(data.get("is_third_party")))
    if row.status == "done":
        row.completed_at = row.completed_at or now()
    else:
        row.completed_at = None
    _operation(db, user, row.student_id, "student_pre_departure_item", row.id, "update", row.status)
    db.commit()
    db.refresh(row)
    return {"item": predeparture_to_dict(row)}


# ---------------- 海外资源 ----------------
def resource_to_dict(row: StudentOverseasResource) -> dict:
    return {
        "id": row.id,
        "country": row.country,
        "category": row.category,
        "category_label": RESOURCE_CATEGORIES.get(row.category, row.category),
        "title": row.title,
        "summary": row.summary,
        "content": row.content,
        "url": row.url,
        "provider": row.provider,
        "cost_note": row.cost_note,
        "is_third_party": bool(row.is_third_party),
        "status": row.status,
        "create_time": to_iso(row.create_time),
        "update_time": to_iso(row.update_time),
    }


def list_resources(db: Session, country: str | None = None, category: str | None = None, keyword: str | None = None) -> dict:
    q = select(StudentOverseasResource).where(StudentOverseasResource.status == 1)
    if country:
        q = q.where(StudentOverseasResource.country == country)
    if category:
        q = q.where(StudentOverseasResource.category == category)
    if keyword:
        kw = f"%{keyword}%"
        q = q.where(or_(StudentOverseasResource.title.ilike(kw), StudentOverseasResource.summary.ilike(kw), StudentOverseasResource.content.ilike(kw)))
    rows = db.scalars(q.order_by(StudentOverseasResource.id.desc()).limit(100)).all()
    return {"items": [resource_to_dict(r) for r in rows]}


def create_resource(db: Session, user: AuthUser, data: dict) -> dict:
    _require_staff_user(user)
    row = StudentOverseasResource(
        country=str(data.get("country") or "通用"), category=str(data.get("category") or "other"),
        title=str(data.get("title") or "").strip(), summary=data.get("summary"), content=data.get("content"),
        url=data.get("url"), provider=data.get("provider"), cost_note=data.get("cost_note"),
        is_third_party=int(bool(data.get("is_third_party"))), status=1,
    )
    if not row.title:
        raise ApiError("缺资源标题", code=4001, http_status=400)
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"resource": resource_to_dict(row)}


def update_resource(db: Session, user: AuthUser, resource_id: int, data: dict) -> dict:
    _require_staff_user(user)
    row = db.get(StudentOverseasResource, resource_id)
    if row is None:
        raise ApiError("海外资源不存在", code=4001, http_status=404)
    for field in ["country", "category", "title", "summary", "content", "url", "provider", "cost_note"]:
        if field in data:
            setattr(row, field, data[field])
    if "is_third_party" in data:
        row.is_third_party = int(bool(data.get("is_third_party")))
    if "status" in data:
        row.status = int(data.get("status") or 0)
    db.commit()
    db.refresh(row)
    return {"resource": resource_to_dict(row)}


def delete_resource(db: Session, user: AuthUser, resource_id: int) -> dict:
    _require_staff_user(user)
    row = db.get(StudentOverseasResource, resource_id)
    if row is None:
        raise ApiError("海外资源不存在", code=4001, http_status=404)
    row.status = 0
    db.commit()
    return {"deleted": True}


def seed_lifecycle_defaults(db: Session) -> dict:
    """默认海外资源种子（幂等：按 country+title 去重）。"""
    seed_rows = [
        ("英国", "community", "留英校友社区", "各校中国学联与校友社群入口，按学校检索。", "第三方公开资源，仅供参考", True),
        ("美国", "career", "在美实习求职工作坊", "面向留学生的简历/面试/OPT 求职工作坊。", "第三方公开资源，费用以主办方为准", True),
        ("澳大利亚", "life", "澳洲新生落地指南", "银行开户、交通卡、手机卡与就医流程。", "第三方公开资源", False),
        ("新加坡", "study", "新加坡高校学习资源", "图书馆、写作中心、选课与教务入口。", "院校公开资源", False),
        ("加拿大", "visa", "加拿大学习许可续签指引", "学签续签材料与体检预约说明。", "官方政策以移民局官网为准", False),
    ]
    created = 0
    for country, category, title, summary, cost_note, is_third in seed_rows:
        existing = db.scalar(select(StudentOverseasResource).where(StudentOverseasResource.country == country, StudentOverseasResource.title == title))
        if existing:
            continue
        db.add(StudentOverseasResource(
            country=country, category=category, title=title, summary=summary,
            content=summary, cost_note=cost_note, is_third_party=int(is_third), status=1,
            provider="机构整理/公开资源",
        ))
        created += 1
    if created:
        db.commit()
    return {"overseas_resources_created": created}
