"""增值转化（M4-07）与老带新优惠。

- 推荐：基于学生画像（国家/专业/意向）+ 只读 course_project 推荐机构项目；
- 线索：需要学生同意，可退订；同意后尝试推送 zenan CRM 线索 API（接口未提供时本地留存，不伪造成功）；
- 老带新：生成推荐码与双方优惠码，被推荐人成功报名后发放优惠。
"""
from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from clients import audit_write_or_raise, llm_invoke, notify_send, push_lead_to_zenan
from config import settings
from deps import AuthUser, require_own_student, require_student_access, accessible_student_ids
from exceptions import ApiError
from models import (
    CourseProject,
    StudentInfo,
    StudentReferral,
    StudentUpsellConsent,
    StudentUpsellLead,
    SysUser,
)
from utils import mask_contact, now

logger = logging.getLogger("qimei.upsell")

LEAD_STATUS_LABELS = {
    "pending_consent": "待学生同意",
    "pending_push": "待推送CRM",
    "pushed": "已推送CRM",
    "waiting_api": "等待CRM接口接入",
    "push_failed": "推送失败",
    "push_unknown": "推送结果待核实",
    "opted_out": "学生已退订",
}
REFERRAL_STATUS_LABELS = {
    "invited": "已邀请",
    "registered": "已注册",
    "enrolled": "已报名",
    "cancelled": "已取消",
}
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _student_name(db: Session, student: StudentInfo) -> str:
    user = db.get(SysUser, student.user_id)
    return user.real_name if user else f"学生{student.id}"


def _student_contact(db: Session, student: StudentInfo) -> str | None:
    user = db.get(SysUser, student.user_id)
    return getattr(user, "contact_info", None) if user else None


# ============================================================
# 同意与退订
# ============================================================
def _lock_consent(db: Session, student_id: int):
    # 同一学生的授权、退订、创建和重试使用统一锁顺序。无授权记录时也能串行化。
    db.scalar(select(StudentInfo.id).where(StudentInfo.id == student_id).with_for_update())
    return db.scalar(select(StudentUpsellConsent).filter_by(student_id=student_id)
                     .with_for_update().execution_options(populate_existing=True))


def _get_consent_row(db: Session, student_id: int) -> StudentUpsellConsent | None:
    return db.scalar(
        select(StudentUpsellConsent).where(StudentUpsellConsent.student_id == student_id)
    )


def consent_to_dict(db: Session, student: StudentInfo) -> dict[str, Any]:
    row = _get_consent_row(db, student.id)
    cooldown = timedelta(days=settings.upsell_prompt_cooldown_days)
    last_prompt = row.last_prompt_time if row else None
    can_prompt = True
    if row and not row.consent and last_prompt and now() - last_prompt < cooldown:
        can_prompt = False
    return {
        "student_id": student.id,
        "consent": bool(row.consent) if row else False,
        "contact_preference": row.contact_preference if row else None,
        "last_prompt_time": last_prompt.isoformat(sep=" ") if last_prompt else None,
        "can_prompt_now": can_prompt,
        "cooldown_days": settings.upsell_prompt_cooldown_days,
        "policy": "只有在学生明确同意后才会将线索推送给顾问；学生可随时退订，退订后不再推送。",
    }


def set_consent(
    db: Session, user: AuthUser, student: StudentInfo, *, consent: bool, contact_preference: str | None = None
) -> dict[str, Any]:
    audit_write_or_raise(
        user.id,
        "student_upsell_consent",
        "StudentUpsellConsent",
        {"student_id": student.id, "consent": consent, "contact_preference": contact_preference},
    )
    row = _lock_consent(db, student.id)
    if row is None:
        row = StudentUpsellConsent(student_id=student.id, consent=0)
    row.consent = 1 if consent else 0
    if not consent:
        row.last_prompt_time = now()
    if contact_preference is not None:
        row.contact_preference = contact_preference
    db.add(row)
    db.flush()
    pushed: list[dict[str, Any]] = []
    if consent:
        pending = db.scalars(
            select(StudentUpsellLead).where(
                StudentUpsellLead.student_id == student.id,
                StudentUpsellLead.status.in_(("pending_consent", "pending_push", "waiting_api", "push_failed")),
            ).order_by(StudentUpsellLead.id).with_for_update().execution_options(populate_existing=True)
        ).all()
        # 整批先审计，避免后续拒绝时此前的线索已经发出。
        for lead in pending:
            _audit_push(user, lead)
        for lead in pending:
            result = _push_lead(db, lead)
            pushed.append({"lead_id": lead.id, "status": lead.status, "message": result.get("message")})
    else:
        pending = db.scalars(
            select(StudentUpsellLead).where(
                StudentUpsellLead.student_id == student.id,
                StudentUpsellLead.status.in_(("pending_consent", "pending_push", "waiting_api", "push_failed")),
            ).with_for_update().execution_options(populate_existing=True)
        ).all()
        for lead in pending:
            lead.status = "opted_out"
            db.add(lead)
    db.commit()
    out = consent_to_dict(db, student)
    out["pushed_leads"] = pushed
    return out


# ============================================================
# 推荐（只读 course_project）
# ============================================================
def _course_to_dict(c: CourseProject, reason: str) -> dict[str, Any]:
    return {
        "id": c.id,
        "project_name": c.project_name,
        "category": c.category,
        "description": c.description,
        "target_audience": c.target_audience,
        "price": float(c.price) if c.price is not None else None,
        "duration": c.duration,
        "tags": c.tags if isinstance(c.tags, list) else [],
        "match_reason": reason,
    }


def recommend_projects(db,student,*,limit=3,current_degree=None,target_degree=None,stage=None,country=None,
                       ielts=None, intake=None, major=None):
    if ielts is not None and (type(ielts) not in (int,float) or not 0 <= ielts <= 9 or ielts*2 != int(ielts*2)):
        raise ApiError("请核对雅思分数", http_status=400)
    fields={"current_degree":current_degree,"target_degree":target_degree,"stage":stage,"country":country}
    missing=[k for k,v in fields.items() if not v or not v.strip()]
    items=[]
    if not missing:
        for c in db.scalars(select(CourseProject).where(CourseProject.status==1).order_by(CourseProject.id)):
            audience=c.target_audience or ""
            title=c.project_name or ""
            tags=set(str(tag) for tag in c.tags or [])
            if not (country in title or country in tags):
                continue
            if target_degree not in title and f"目标:{target_degree}" not in tags:
                continue
            if (current_degree not in audience or stage not in audience
                    or any(f"不招{v}" in audience for v in (current_degree,stage))):
                continue
            item=_course_to_dict(c,f"项目面向{current_degree}{stage}学生，目的地为{country}，目标为{target_degree}")
            # 只执行目录明示的条件，缺字段或矛盾时保留待核实状态。
            criteria = {}
            for tag in tags:
                key, sep, value = tag.replace("：",":").partition(":")
                if sep and value.strip() and key in ("最低雅思","入学季","本科专业"):
                    criteria.setdefault(key, set()).add(value.strip())
            pending = ["成绩要求","院校最终资格"]
            checked = []
            if "最低雅思" not in criteria:
                pending.append("语言要求")
            else:
                options = criteria["最低雅思"]
                try:
                    floor = float(next(iter(options)))
                except ValueError:
                    floor = -1
                if len(options)!=1 or not 0 <= floor <= 9 or floor*2 != int(floor*2):
                    pending.append("语言门槛待目录复核")
                elif ielts is None:
                    pending.append("雅思")
                elif ielts < floor:
                    continue
                else:
                    checked.append("雅思")
            mismatch = False
            for key,value in (("入学季",intake), ("本科专业",major)):
                if not value or key not in criteria:
                    pending.append(key)
                elif value not in criteria[key]:
                    mismatch = True
                else:
                    checked.append(key)
            if mismatch:
                continue
            item.update(pending_checks=pending, checked=checked,
                        criteria={k:sorted(v) for k,v in criteria.items()}, eligibility="pending_verification")
            items.append(item)
            if len(items)>=min(max(1,limit),10):
                break
    copy=("请补充当前学历、目标学历、完成阶段和目标国家。" if missing else
          "以下是待核实的升学规划选项，具体条件以院校要求为准。" if items else "当前目录没有符合这些条件的项目。")
    return {"student_id":student.id,"title":"升学规划","items":items,"missing":missing,
            "copy":copy,"consent":consent_to_dict(db,student)}


def lead_to_dict(db: Session, lead: StudentUpsellLead, *, viewer_is_staff: bool) -> dict[str, Any]:
    student = db.get(StudentInfo, lead.student_id)
    return {
        "id": lead.id,
        "student_id": lead.student_id,
        "student_name": _student_name(db, student) if student else "",
        "contact": _student_contact(db, student) if student and viewer_is_staff else None,
        "interest_type": lead.interest_type,
        "intended_country": lead.intended_country,
        "note": lead.note,
        "source": lead.source,
        "status": lead.status,
        "status_label": LEAD_STATUS_LABELS.get(lead.status, lead.status),
        "zenan_lead_id": lead.zenan_lead_id,
        "push_response": lead.push_response,
        "create_time": lead.create_time.isoformat(sep=" ") if lead.create_time else None,
        "update_time": lead.update_time.isoformat(sep=" ") if lead.update_time else None,
    }


def _audit_push(user: AuthUser, lead: StudentUpsellLead) -> None:
    audit_write_or_raise(user.id, "student_upsell_lead", "StudentUpsellLead",
                         {"lead_id": lead.id, "student_id": lead.student_id, "action": "push"})


def _push_lead(db: Session, lead: StudentUpsellLead) -> dict[str, Any]:
    if lead.status == "opted_out":
        return {"success": False, "status": "opted_out", "message": "原线索已退订，请由学生重新发起。"}
    if lead.status == "pushed" and lead.zenan_lead_id:
        return {"success": True, "status": "pushed", "zenan_lead_id": lead.zenan_lead_id,
                "message": "已推送，无需重复提交。"}
    if lead.status in ("push_unknown", "pushed"):
        return {"success": False, "status": "push_unknown", "zenan_lead_id": None,
                "message": "上次推送结果待核实，已阻止重复提交。"}
    student = db.get(StudentInfo, lead.student_id)
    if student is None:
        raise ApiError("线索关联的学生不存在", code=4001, http_status=404)
    consent = _lock_consent(db, student.id)
    if not consent or not consent.consent:
        lead.status = "pending_consent"
        lead.push_response = "学生尚未同意接收增值服务推荐，未推送"
        db.add(lead)
        return {"success": False, "status": "pending_consent", "message": lead.push_response}
    payload = {
        "source": "qimei_upsell",
        "local_lead_id": lead.id,
        "student_id": student.id,
        "student_name": _student_name(db, student),
        "contact": _student_contact(db, student),
        "interest_type": lead.interest_type,
        "intended_country": lead.intended_country,
        "contact_preference": consent.contact_preference,
    }
    result = push_lead_to_zenan(payload)
    if result["success"]:
        other = db.scalar(select(StudentUpsellLead.id).where(
            StudentUpsellLead.zenan_lead_id == result["zenan_lead_id"],
            StudentUpsellLead.id != lead.id,
        ))
        if other is not None:
            result = {"success": False, "status": "push_unknown", "zenan_lead_id": None,
                      "message": "CRM 回执与其他线索冲突，请先核对。"}
    lead.zenan_lead_id = result.get("zenan_lead_id")
    lead.status = result.get("status", "push_failed")
    lead.push_response = json.dumps(result, ensure_ascii=False)
    db.add(lead)
    db.flush()  # autoflush=False，同批后续线索也要能查到已使用的回执。
    return result


def create_lead(
    db: Session,
    user: AuthUser,
    student: StudentInfo,
    *,
    interest_type: str | None = None,
    intended_country: str | None = None,
    note: str | None = None,
    source: str = "page",
    attempt_push: bool = True,
) -> dict[str, Any]:
    interest_type = (interest_type or "升学规划").strip()
    audit_write_or_raise(
        user.id,
        "student_upsell_lead",
        "StudentUpsellLead",
        {"student_id": student.id, "interest_type": interest_type, "intended_country": intended_country},
    )
    consent = _lock_consent(db, student.id)
    lead = StudentUpsellLead(
        student_id=student.id,
        interest_type=interest_type,
        intended_country=intended_country or student.abroad_country,
        note=note,
        source=source,
        status="pending_consent",
    )
    db.add(lead)
    db.flush()
    push_result: dict[str, Any] | None = None
    if consent and consent.consent:
        lead.status = "pending_push"
        if attempt_push:
            _audit_push(user, lead)
            push_result = _push_lead(db, lead)
    else:
        lead.status = "pending_consent"
    db.commit()
    db.refresh(lead)
    return {
        "lead": lead_to_dict(db, lead, viewer_is_staff=user.is_staff),
        "push_result": push_result,
        "consent_required": lead.status == "pending_consent",
        "message": (
            "学生尚未同意接收增值服务推荐，线索暂存待同意，不会推送给顾问。"
            if lead.status == "pending_consent"
            else (push_result or {}).get("message", "")
        ),
    }


def list_leads(
    db: Session, user: AuthUser, *, student_id: int | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    stmt = select(StudentUpsellLead).order_by(StudentUpsellLead.id.desc())
    if user.is_student:
        own = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if own is None:
            raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
        if student_id is not None and student_id != own.id:
            raise ApiError("学生仅可访问本人数据", code=4001, http_status=403)
        stmt = stmt.where(StudentUpsellLead.student_id == own.id)
    elif user.is_staff:
        # 仅在学生仍同意联系时提供营销工作列表。原退订记录不因重新授权而恢复。
        stmt = stmt.join(StudentUpsellConsent, StudentUpsellConsent.student_id == StudentUpsellLead.student_id).where(
            StudentUpsellConsent.consent == 1, StudentUpsellLead.status != "opted_out")
        if not user.is_manager:
            stmt = stmt.where(StudentUpsellLead.student_id.in_(accessible_student_ids(db, user)))
        if student_id is not None:
            stmt = stmt.where(StudentUpsellLead.student_id == student_id)
    else:
        raise ApiError("无权查看线索", http_status=403)
    if status:
        stmt = stmt.where(StudentUpsellLead.status == status)
    return [
        lead_to_dict(db, lead, viewer_is_staff=user.is_staff)
        for lead in db.scalars(stmt).all()
    ]


def manual_push_lead(db: Session, user: AuthUser, lead_id: int) -> dict[str, Any]:
    sid = db.scalar(select(StudentUpsellLead.student_id).where(StudentUpsellLead.id == lead_id))
    if sid is None:
        raise ApiError("线索不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, sid, populate_existing=True)
    if student is None or not (user.is_staff or user.is_student):
        raise ApiError("线索不可用", http_status=403)
    require_student_access(db, user, student)
    consent = _lock_consent(db, sid)
    lead = db.scalar(select(StudentUpsellLead).where(StudentUpsellLead.id == lead_id)
                     .with_for_update().execution_options(populate_existing=True))
    if lead is None:
        raise ApiError("线索不存在", code=4001, http_status=404)
    if user.is_staff and (not consent or not consent.consent or lead.status == "opted_out"):
        raise ApiError("学生未授权本次联系", http_status=403)
    if lead.status not in ("pushed", "push_unknown", "opted_out"):
        _audit_push(user, lead)
    result = _push_lead(db, lead)
    db.commit()
    db.refresh(lead)
    return {
        "lead": lead_to_dict(db, lead, viewer_is_staff=user.is_staff),
        "push_result": result,
        "message": result.get("message", ""),
    }


# ============================================================
# 老带新推荐与优惠
# ============================================================
def referral_program() -> dict[str, Any]:
    return {"rules":["受邀人自行同意关联账号，每个账号只能关联一次。","撤回或取消报名后保留历史，不发放奖励。"],
            "reward_type":"unconfirmed","reward_status":"none"}


def _unique_code(db: Session, prefix: str, length: int = 8) -> str:
    for _ in range(20):
        candidate = prefix + "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))
        exists = db.scalar(
            select(StudentReferral.id).where(
                (StudentReferral.referral_code == candidate)
                | (StudentReferral.referrer_discount_code == candidate)
                | (StudentReferral.referee_discount_code == candidate)
            )
        )
        if not exists:
            return candidate
    raise ApiError("生成优惠码失败，请重试", code=5000, http_status=500)


def referral_to_dict(db: Session, r: StudentReferral, *, viewer: AuthUser) -> dict[str, Any]:
    return {"id":r.id, "referral_code":r.referral_code, "status":r.status,
            "status_label":REFERRAL_STATUS_LABELS.get(r.status,r.status),
            "reward_status":"none" if r.reward_status=="none" else "review_required",
            "create_time":r.create_time.isoformat(), "program":referral_program()}


def create_referral(db,user,data):
    referrer=require_own_student(db,user)
    if any(v is not None for v in data.values()):
        raise ApiError("仅可生成邀请码，请勿代填他人个人信息",http_status=400)
    audit_write_or_raise(user.id,"student_referral","StudentReferral",{"action":"invite","student_id":referrer.id})
    row=StudentReferral(referrer_student_id=referrer.id,referral_code=_unique_code(db,"QM",12),
                        referee_name="待本人同意",reward_type="unconfirmed",
                        referrer_discount_percent=0,referee_discount_percent=0)
    db.add(row)
    db.commit()
    return referral_to_dict(db,row,viewer=user)


def respond_referral(db,user,code,consent):
    student=require_own_student(db,user)
    db.scalar(select(StudentInfo.id).where(StudentInfo.id==student.id).with_for_update())
    row=db.scalar(select(StudentReferral).filter_by(referral_code=code).with_for_update().execution_options(populate_existing=True))
    if not row or row.referrer_student_id==student.id or row.referee_student_id not in (None,student.id):
        raise ApiError("邀请码不可用",http_status=404)
    if consent is True:
        if row.referee_student_id==student.id and row.status in ("registered","enrolled"):
            return referral_to_dict(db,row,viewer=user)
        if row.status!="invited" or db.scalar(select(StudentReferral.id).filter_by(referee_student_id=student.id).with_for_update()):
            raise ApiError("邀请已失效或已关联",http_status=409)
    elif consent is not False or row.referee_student_id!=student.id:
        raise ApiError("需由受邀人明确选择同意或撤回",http_status=400)
    audit_write_or_raise(user.id,"student_referral","StudentReferral",{"id":row.id,"consent":consent})
    row.referee_student_id=student.id
    row.status="registered" if consent else "cancelled"
    db.commit()
    return referral_to_dict(db,row,viewer=user)


def list_referrals(
    db: Session, user: AuthUser, *, status: str | None = None, student_id: int | None = None
) -> list[dict[str, Any]]:
    stmt = select(StudentReferral).order_by(StudentReferral.id.desc())
    if user.is_student:
        own = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if own is None:
            raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
        if student_id is not None and student_id != own.id:
            raise ApiError("学生仅可访问本人数据", code=4001, http_status=403)
        stmt = stmt.where((StudentReferral.referrer_student_id == own.id)|(StudentReferral.referee_student_id==own.id))
    elif not (user.is_admin or user.is_manager):
        stmt=stmt.where(StudentReferral.referrer_student_id.in_(accessible_student_ids(db,user) or [-1]))
        if student_id is not None:
            stmt=stmt.where(StudentReferral.referrer_student_id==student_id)
    elif student_id is not None:
        stmt = stmt.where(StudentReferral.referrer_student_id == student_id)
    if status:
        stmt = stmt.where(StudentReferral.status == status)
    return [referral_to_dict(db, r, viewer=user) for r in db.scalars(stmt).all()]


def update_referral_status(
    db: Session, user: AuthUser, referral_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    r = db.get(StudentReferral, referral_id, with_for_update=True,populate_existing=True)
    if r is None:
        raise ApiError("推荐记录不存在", code=4001, http_status=404)
    require_student_access(db,user,db.get(StudentInfo,r.referrer_student_id))
    target = data.get("status")
    if target not in ("registered", "enrolled", "cancelled"):
        raise ApiError("status 只能为 registered/enrolled/cancelled", code=4001, http_status=400)
    if r.status == target:
        out = referral_to_dict(db, r, viewer=user)
        out["program"] = referral_program()
        return out
    if (target=="registered" or r.status=="cancelled" or target=="enrolled" and
            (r.status!="registered" or not r.referee_student_id)):
        raise ApiError("需要受邀人本人同意，已撤回不可重新归因",http_status=409)
    audit_write_or_raise(
        user.id,
        "student_referral",
        "StudentReferral",
        {"referral_id": r.id, "from_status": r.status, "to_status": target},
    )
    r.status = target
    if target=="enrolled":
        r.enrolled_at=now()
    if r.reward_status != "none":
        r.reward_status="pending"
    db.add(r)
    db.commit()
    db.refresh(r)
    out = referral_to_dict(db, r, viewer=user)
    out["program"] = referral_program()
    return out
