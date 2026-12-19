"""学业考务（M4-04）：关键节点、可配置提醒、节点变更同步、成绩查询与建议。"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from services import schedule
from sqlalchemy.orm import Session

from clients import audit_write_or_raise, llm_invoke, notify_send
from deps import AuthUser, accessible_student_ids, can_access_student
from exceptions import ApiError
from models import (
    AcademicDeadline,
    StudentAdminService,
    StudentCustomReminder,
    StudentDeadlineReminderLog,
    StudentDeadlineSetting,
    StudentExamApplication,
    StudentInfo,
    StudentScore,
    SysUser,
)
from services import notification_service as delivery
from utils import days_left, now, today

logger = logging.getLogger("qimei.academic")

DEADLINE_TYPES = ("paper", "exam", "application", "visa", "other")
DEADLINE_TYPE_LABELS = {
    "paper": "论文",
    "exam": "考试",
    "application": "申请",
    "visa": "签证",
    "other": "其他",
}
DEADLINE_STATUS_LABELS = {
    "pending": "待处理",
    "reminded": "已提醒",
    "done": "已完成",
    "missed": "已逾期",
}
DEFAULT_REMIND_DAYS = [3, 1]
EXAM_APPLICATION_STATUS = {
    "submitted": "已提交",
    "processing": "处理中",
    "approved": "已通过",
    "rejected": "已驳回",
    "cancelled": "已取消",
}
CUSTOM_REMINDER_STATUS = {"unknown": "待核实", "sending": "发送中", "pending": "待提醒", "sent": "已提醒", "cancelled": "已取消"}


def _parse_dt(value: Any, field: str = "deadline") -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ApiError(f"{field} 时间格式应为 YYYY-MM-DD HH:MM:SS", code=4001, http_status=400)


def _clean_days(days: Any) -> list[int]:
    if days is None:
        return []
    if isinstance(days, str):
        days = [int(x) for x in days.replace("，", ",").split(",") if x.strip().isdigit()]
    if not isinstance(days, list):
        raise ApiError("reminder_days 应为整数数组", code=4001, http_status=400)
    result: list[int] = []
    for d in days:
        try:
            n = int(d)
        except (TypeError, ValueError) as exc:
            raise ApiError("reminder_days 应为整数数组", code=4001, http_status=400) from exc
        if n < 0 or n > 60:
            raise ApiError("提前提醒天数应在 0~60 之间", code=4001, http_status=400)
        if n not in result:
            result.append(n)
    return sorted(result, reverse=True)


def _student_user_id(db: Session, student_id: int) -> int | None:
    student = db.get(StudentInfo, student_id)
    return student.user_id if student else None


def _student_name(db: Session, student_id: int | None) -> str:
    if student_id is None:
        return "全体学生"
    student = db.get(StudentInfo, student_id)
    if student is None:
        return ""
    user = db.get(SysUser, student.user_id)
    return user.real_name if user else ""


def _effective_setting(
    db: Session, student_id: int, deadline: AcademicDeadline
) -> tuple[bool, list[int]]:
    setting = db.scalar(
        select(StudentDeadlineSetting).where(
            StudentDeadlineSetting.student_id == student_id,
            StudentDeadlineSetting.deadline_id == deadline.id,
        )
    )
    if setting is not None:
        if not setting.enabled:
            return False, []
        days = setting.remind_days
        if days is None:
            days = deadline.reminder_days or DEFAULT_REMIND_DAYS
        return True, _clean_days(days)
    if not deadline.reminder_enabled:
        return False, []
    days = deadline.reminder_days or DEFAULT_REMIND_DAYS
    return True, _clean_days(days)


def _overdue(deadline: AcademicDeadline) -> bool:
    return deadline.deadline < now() and deadline.status not in ("done", "missed")


def deadline_to_dict(db: Session, d: AcademicDeadline, *, for_student_id: int | None = None) -> dict[str, Any]:
    left = days_left(d.deadline)
    enabled, days = (True, d.reminder_days or DEFAULT_REMIND_DAYS)
    if for_student_id is not None:
        enabled, days = _effective_setting(db, for_student_id, d)
    user = db.get(SysUser, _student_user_id(db, d.student_id)) if d.student_id else None
    return {
        "id": d.id,
        "student_id": d.student_id,
        "student_name": user.real_name if user else "全体学生",
        "deadline_type": d.deadline_type,
        "deadline_type_label": DEADLINE_TYPE_LABELS.get(d.deadline_type, d.deadline_type),
        "country": getattr(d, "country", None) or "通用",
        "exam_name": getattr(d, "exam_name", None) or "",
        "title": d.title,
        "description": d.description,
        "deadline": d.deadline.isoformat(sep=" "),
        "days_left": days_left(d.deadline),
        "is_overdue": _overdue(d),
        "reminder_enabled": bool(enabled),
        "reminder_days": days,
        "status": d.status,
        "status_label": DEADLINE_STATUS_LABELS.get(d.status, d.status),
        "create_time": d.create_time.isoformat(sep=" ") if d.create_time else None,
        "update_time": d.update_time.isoformat(sep=" ") if d.update_time else None,
    }


# ============================================================
# 查询
# ============================================================
def list_deadlines(
    db: Session,
    user: AuthUser,
    *,
    student_id: int | None = None,
    include_done: bool = True,
    country: str | None = None,
    exam_name: str | None = None,
) -> list[dict[str, Any]]:
    now_dt = now()
    if user.is_student:
        student = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if student is None:
            raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
        stmt = select(AcademicDeadline).where(
            or_(AcademicDeadline.student_id == student.id, AcademicDeadline.student_id.is_(None))
        )
        target_student = student
    else:
        accessible = accessible_student_ids(db, user)
        if student_id is not None:
            student = db.get(StudentInfo, student_id)
            if student is None:
                raise ApiError("学生不存在", code=4001, http_status=404)
            if not can_access_student(db, user, student):
                raise ApiError("无权访问该学生数据", code=4001, http_status=403)
            stmt = select(AcademicDeadline).where(
                or_(AcademicDeadline.student_id == student.id, AcademicDeadline.student_id.is_(None))
            )
            target_student = student
        else:
            stmt = select(AcademicDeadline).where(
                or_(
                    AcademicDeadline.student_id.is_(None),
                    AcademicDeadline.student_id.in_(accessible) if accessible else False,
                )
            )
            target_student = None
    if not include_done:
        stmt = stmt.where(AcademicDeadline.status != "done")
    rows = db.scalars(
        stmt.order_by(AcademicDeadline.deadline.asc(), AcademicDeadline.id.asc())
    ).all()
    if country:
        rows = [d for d in rows if (getattr(d, "country", None) or "通用") == country]
    if exam_name:
        rows = [d for d in rows if exam_name in (getattr(d, "exam_name", None) or "") or exam_name in (d.title or "")]
    return [deadline_to_dict(db, d, for_student_id=target_student.id if target_student else None) for d in rows]


def query_deadlines_for_student(
    db: Session,
    student: StudentInfo,
    *,
    country: str | None = None,
    exam_name: str | None = None,
    deadline_type: str | None = None,
) -> list[dict[str, Any]]:
    """学业考务对话查询：只读本人 + 公共节点，按国家/考试名称逐步消歧。"""
    stmt = select(AcademicDeadline).where(
        or_(AcademicDeadline.student_id == student.id, AcademicDeadline.student_id.is_(None))
    )
    rows = db.scalars(stmt.order_by(AcademicDeadline.deadline.asc(), AcademicDeadline.id.asc())).all()
    matched: list[AcademicDeadline] = []
    for r in rows:
        r_country = getattr(r, "country", None) or ""
        r_exam = getattr(r, "exam_name", None) or ""
        r_title = r.title or ""
        if country and r_country and r_country != country:
            continue
        if country and not r_country and country not in r_title and country != "通用":
            continue
        if exam_name:
            hit = (
                exam_name in r_exam
                or exam_name in r_title
                or (r_exam and r_exam in exam_name)
            )
            if not hit:
                continue
        if deadline_type and r.deadline_type != deadline_type:
            continue
        matched.append(r)
    return [deadline_to_dict(db, d, for_student_id=student.id) for d in matched]


def get_deadline(db: Session, user: AuthUser, deadline_id: int) -> AcademicDeadline:
    d = db.get(AcademicDeadline, deadline_id)
    if d is None:
        raise ApiError("节点不存在", code=4001, http_status=404)
    if d.student_id is not None:
        student = db.get(StudentInfo, d.student_id)
        if student is None:
            raise ApiError("节点关联的学生不存在", code=4001, http_status=404)
        if not (user.is_student and student.user_id == user.id) and not (
            user.is_staff and can_access_student(db, user, student)
        ):
            raise ApiError("无权访问该节点", code=4001, http_status=403)
    elif user.is_student:
        pass  # 全体学生的公共节点，学生可见
    return d


def _recipient_students(db: Session, d: AcademicDeadline) -> list[StudentInfo]:
    if d.student_id is not None:
        s = db.get(StudentInfo, d.student_id)
        return [s] if s else []
    return list(
        db.scalars(select(StudentInfo).where(StudentInfo.status == "active").order_by(StudentInfo.id)).all()
    )


def _notify_students(
    db: Session,
    d: AcademicDeadline,
    *,
    notification_type: str,
    title: str,
    content_builder,
    related_type: str,
) -> int:
    sent = 0
    for s in _recipient_students(db, d):
        res = notify_send(
            db,
            user_id=s.user_id,
            notification_type=notification_type,
            title=title,
            content=content_builder(s),
            target_url="/qimei/?view=academic",
            channels=["system"],
            related_type=related_type,
            related_id=d.id,
        )
        if res.get("send_status") == "sent":
            sent += 1
    return sent


# ============================================================
# 写操作
# ============================================================
def create_deadline(db: Session, user: AuthUser, data: dict[str, Any]) -> dict[str, Any]:
    deadline_type = data.get("deadline_type", "other")
    if deadline_type not in DEADLINE_TYPES:
        raise ApiError("deadline_type 不合法", code=4001, http_status=400)
    title = (data.get("title") or "").strip()
    if not title:
        raise ApiError("title 不能为空", code=4001, http_status=400)
    dt = _parse_dt(data.get("deadline"))
    days = _clean_days(data.get("reminder_days")) or DEFAULT_REMIND_DAYS
    student_id = data.get("student_id")
    if student_id is not None:
        student = db.get(StudentInfo, int(student_id))
        if student is None:
            raise ApiError("学生不存在", code=4001, http_status=404)
        if not can_access_student(db, user, student):
            raise ApiError("无权为该学生创建节点", code=4001, http_status=403)
    country = (str(data.get("country") or "").strip() or None)
    exam_name = (str(data.get("exam_name") or "").strip() or None)
    audit_write_or_raise(
        user.id,
        "academic_deadline",
        "AcademicDeadline",
        {
            "student_id": student_id,
            "title": title,
            "deadline": dt.isoformat(),
            "deadline_type": deadline_type,
            "country": country,
            "exam_name": exam_name,
        },
    )
    d = AcademicDeadline(
        student_id=int(student_id) if student_id is not None else None,
        deadline_type=deadline_type,
        title=title,
        description=data.get("description"),
        country=country,
        exam_name=exam_name,
        deadline=dt,
        reminder_enabled=1 if data.get("reminder_enabled", True) else 0,
        reminder_days=days,
        status="pending",
    )
    db.add(d)
    db.flush()
    notified = 0
    if d.reminder_enabled:
        notified = _notify_students(
            db,
            d,
            notification_type="deadline_created",
            title=f"新的{DEADLINE_TYPE_LABELS.get(d.deadline_type, '')}节点：{d.title}",
            content_builder=lambda s: (
                f"你有一个新的关键节点“{d.title}”，截止时间：{d.deadline.strftime('%Y-%m-%d %H:%M')}，"
                f"请及时关注并提前准备。"
            ),
            related_type="academic_deadline",
        )
    db.commit()
    db.refresh(d)
    out = deadline_to_dict(db, d)
    out["notified_students"] = notified
    return out


def update_deadline(
    db: Session, user: AuthUser, deadline_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    d = get_deadline(db, user, deadline_id)
    old_deadline = d.deadline
    old_title = d.title
    fields = {"节点类型":"deadline_type", "标题":"title", "说明":"description", "国家":"country",
              "考试名称":"exam_name", "截止时间":"deadline", "提醒开关":"reminder_enabled", "提醒天数":"reminder_days"}
    previous = {label:getattr(d, field) for label,field in fields.items()}
    changes: list[str] = []
    if "deadline_type" in data and data["deadline_type"] is not None:
        if data["deadline_type"] not in DEADLINE_TYPES:
            raise ApiError("deadline_type 不合法", code=4001, http_status=400)
        d.deadline_type = data["deadline_type"]
        changes.append("节点类型")
    if "title" in data and data["title"] is not None:
        title = str(data["title"]).strip()
        if not title:
            raise ApiError("title 不能为空", code=4001, http_status=400)
        d.title = title
        changes.append("标题")
    if "description" in data and data["description"] is not None:
        d.description = data["description"]
        changes.append("说明")
    if "country" in data and data["country"] is not None:
        d.country = str(data["country"]).strip() or None
        changes.append("国家")
    if "exam_name" in data and data["exam_name"] is not None:
        d.exam_name = str(data["exam_name"]).strip() or None
        changes.append("考试名称")
    if "deadline" in data and data["deadline"] is not None:
        d.deadline = _parse_dt(data["deadline"])
        changes.append("截止时间")
    if "reminder_enabled" in data and data["reminder_enabled"] is not None:
        d.reminder_enabled = 1 if data["reminder_enabled"] else 0
        changes.append("提醒开关")
    if "reminder_days" in data and data["reminder_days"] is not None:
        d.reminder_days = _clean_days(data["reminder_days"])
        changes.append("提醒天数")

    changes = [label for label in changes if previous[label] != getattr(d,fields[label])]
    if not changes:
        return {**deadline_to_dict(db,d), "changes":[], "notified_students":0}
    audit_write_or_raise(
        user.id,
        "academic_deadline",
        "AcademicDeadline",
        {"deadline_id": d.id, "changes": changes, "deadline": d.deadline.isoformat(), "title": d.title},
    )
    d.update_time = now()
    db.add(d)
    # 节点变更同步：清空旧提醒记录，下次扫描按新时间重新提醒
    if d.deadline != old_deadline:
        db.execute(delete(StudentDeadlineReminderLog).where(StudentDeadlineReminderLog.deadline_id == d.id))
    if d.status in ("reminded", "missed"):
        d.status = "pending"
    notified = 0
    if d.reminder_enabled:
        changed_desc = "、".join(changes) or "节点信息"
        notified = _notify_students(
            db,
            d,
            notification_type="deadline_changed",
            title=f"节点变更通知：{d.title}",
            content_builder=lambda s: (
                f"你的关键节点“{d.title}”已更新（{changed_desc}，原为“{old_title}”）："
                f"最新截止时间 {d.deadline.strftime('%Y-%m-%d %H:%M')}，请以最新时间为准安排复习/材料准备。"
            ),
            related_type="academic_deadline",
        )
    db.commit()
    db.refresh(d)
    out = deadline_to_dict(db, d)
    out["changes"] = changes
    out["notified_students"] = notified
    return out


def set_deadline_status(
    db: Session, user: AuthUser, deadline_id: int, status: str
) -> dict[str, Any]:
    if status not in ("pending", "done"):
        raise ApiError("status 只能为 pending/done", code=4001, http_status=400)
    d = get_deadline(db, user, deadline_id)
    if d.student_id is None and user.is_student:
        raise ApiError("公共节点仅工作人员可修改状态", code=4001, http_status=403)
    audit_write_or_raise(
        user.id, "academic_deadline", "AcademicDeadline", {"deadline_id": d.id, "status": status}
    )
    d.status = status
    db.add(d)
    db.commit()
    db.refresh(d)
    return deadline_to_dict(db, d)


def update_student_setting(
    db: Session, student: StudentInfo, deadline_id: int, *, enabled: bool, remind_days: Any
) -> dict[str, Any]:
    d = db.get(AcademicDeadline, deadline_id)
    if d is None:
        raise ApiError("节点不存在", code=4001, http_status=404)
    if d.student_id is not None and d.student_id != student.id:
        raise ApiError("无权设置该节点提醒", code=4001, http_status=403)
    days = _clean_days(remind_days)
    if enabled and not days:
        days = DEFAULT_REMIND_DAYS
    audit_write_or_raise(
        student.user_id,
        "student_deadline_setting",
        "StudentDeadlineSetting",
        {"student_id": student.id, "deadline_id": deadline_id, "enabled": enabled, "remind_days": days},
    )
    setting = db.scalar(
        select(StudentDeadlineSetting).where(
            StudentDeadlineSetting.student_id == student.id,
            StudentDeadlineSetting.deadline_id == deadline_id,
        )
    )
    if setting is None:
        setting = StudentDeadlineSetting(
            student_id=student.id, deadline_id=deadline_id, enabled=1, remind_days=days
        )
    setting.enabled = 1 if enabled else 0
    setting.remind_days = days
    db.add(setting)
    db.commit()
    db.refresh(setting)
    return {
        "deadline_id": deadline_id,
        "enabled": bool(setting.enabled),
        "remind_days": setting.remind_days or [],
        "deadline": deadline_to_dict(db, d, for_student_id=student.id),
    }


# ============================================================
# 提醒扫描（后台线程/手动触发）
# ============================================================
def scan_reminders(db: Session, *, current: datetime | None = None) -> dict[str, Any]:
    current = current or now()
    day = current.date()
    deadlines = db.scalars(
        select(AcademicDeadline).where(
            AcademicDeadline.reminder_enabled == 1,
            AcademicDeadline.status.in_(("pending", "reminded")),
        )
    ).all()
    stats = delivery.counters()
    missed = 0
    audited = False

    def audit_scan():
        nonlocal audited
        if not audited:
            audit_write_or_raise("system", "student_deadline_reminder_log", "StudentDeadlineReminderLog",
                                 {"scan_date": day.isoformat(), "action": "scan"})
            audited = True

    for d in deadlines:
        recipients = _recipient_students(db, d)
        if not recipients:
            continue
        if d.deadline < current:
            if d.status != "missed":
                audit_scan()
                d.status = "missed"
                db.add(d)
                missed += 1
            continue
        left = (d.deadline.date() - day).days
        for s in recipients:
            enabled, days = _effective_setting(db, s.id, d)
            if not enabled or left not in days:
                continue
            log = delivery.deadline_log(db, d.id, s.id, left, day)
            if log and log.status == "sent":
                stats["skipped"] += 1
                continue
            audit_scan()
            status = delivery.submit(db, "deadline_reminder", d.id, s.id, s.user_id, current,
                                     days_before=left, legacy=log is not None)
            stats[status] += 1
    db.commit()
    return {"scan_date": day.isoformat(), "scanned": len(deadlines), "missed_marked": missed, **stats}


def upcoming_summary(db: Session, user: AuthUser) -> dict[str, Any]:
    items = list_deadlines(db, user, include_done=False)
    upcoming = [i for i in items if not i["is_overdue"]]
    overdue = [i for i in items if i["is_overdue"]]
    within7 = [i for i in upcoming if i["days_left"] <= 7]
    return {"total": len(items), "within7": len(within7), "overdue": len(overdue), "upcoming": upcoming[:5]}


# ============================================================
# 成绩查询与建议（只读 student_score）
# ============================================================
def score_rows(db: Session, student_id: int) -> list[dict[str, Any]]:
    from sqlalchemy import column, inspect
    from sqlalchemy.exc import SQLAlchemyError

    # 教务表只读。旧库无状态列时不推断缺考，也不把创建时间当作同步时间。
    try:
        names = {c["name"] for c in inspect(db.connection()).get_columns("student_score")}
        optional = [column(name) for name in ("publication_status","synced_at") if name in names]
        records = db.execute(select(StudentScore, *optional).where(StudentScore.student_id == student_id)
                             .order_by(StudentScore.semester.desc(), StudentScore.id.desc())).all()
    except SQLAlchemyError as exc:
        raise ApiError("成绩来源暂不可用，请稍后重试", code=5000, http_status=503) from exc
    scores = []
    labels = {"published":"已发布", "unknown":"待核实", "absent":"缺考",
              "unpublished":"未发布", "source_error":"同步异常"}
    for record in records:
        r = record[0]
        flag = record._mapping.get("publication_status")
        state = flag if flag in labels else "unknown"
        if "publication_status" not in names and r.score is not None:
            state = "published"
        if state == "published" and r.score is None:
            state = "unknown"
        synced = record._mapping.get("synced_at")
        scores.append({
            "id":r.id, "course_name":r.course_name, "publication":state, "publication_label":labels[state],
            "score":float(r.score) if state == "published" else None,
            "semester":r.semester, "credit":float(r.credit) if r.credit is not None else None,
            "create_time":r.create_time.isoformat(sep=" ") if r.create_time else None,
            "synced_at":str(synced) if synced else None,
        })
    return scores


def list_scores(db: Session, student: StudentInfo, *, with_advice: bool = True) -> dict[str, Any]:
    scores = score_rows(db, student.id)
    scored = [s["score"] for s in scores if s["score"] is not None]
    avg = round(sum(scored) / len(scored), 2) if scored else None
    low = [s for s in scores if s["score"] is not None and s["score"] < 60]
    advice = ""
    if with_advice:
        advice = _score_advice_text(scores, avg, low) if scored else "当前暂无可核实的成绩，请向教务确认发布或缺考情况。"
    return {
        "student_id": student.id,
        "source": "student_score", "read_only": True,
        "synced_at": max((r["synced_at"] for r in scores if r["synced_at"]), default=None),
        "state": "available" if scored else ("source_error" if any(
            r["publication"]=="source_error" for r in scores) else "unknown" if scores else "empty"),
        "advice_source": "local_rules",
        "scores": scores,
        "average": avg,
        "low_count": len(low),
        "advice": advice,
    }


def _score_advice_text(scores: list[dict[str, Any]], avg: float | None, low: list[dict[str, Any]]) -> str:
    if not scores:
        return "暂未查询到你的成绩记录，可联系班主任确认教务成绩是否已录入。"
    parts: list[str] = []
    if avg is not None:
        parts.append(f"当前平均分 {avg} 分。")
    if low:
        names = "、".join(f"{s['course_name']}（{s['score']}分）" for s in low)
        parts.append(
            f"有 {len(low)} 门课程未达 60 分：{names}。建议优先预约任课老师/班主任梳理薄弱知识点，"
            "制定补考或重修计划，并把复习任务拆分为每周可完成的小目标。"
        )
    else:
        parts.append("已记录分数均不低于 60 分，建议保持当前学习节奏，适当关注优势课程的进一步提升。")
    parts.append("如对成绩有疑问，请联系班主任核对（成绩由教务系统维护，本助手仅提供查询与建议）。")
    return "".join(parts)


# ============================================================
# 教务服务记录（只读 student_admin_service，属于俊钦模块，仅展示）
# ============================================================
def list_service_records(db: Session, student: StudentInfo) -> dict[str, Any]:
    rows = db.scalars(
        select(StudentAdminService)
        .where(StudentAdminService.student_id == student.id)
        .order_by(StudentAdminService.id.desc())
        .limit(50)
    ).all()
    return {
        "read_only": True,
        "note": "教务服务记录（请假/考务查询）由教务模块维护，此处仅作只读展示，不提供新增/审批。",
        "source": "student_admin_service", "synced_at": None,
        "records": [
            {
                "id": r.id,
                "service_type": r.service_type,
                "leave_type": r.leave_type,
                "start_time": r.start_time.isoformat(sep=" ") if r.start_time else None,
                "end_time": r.end_time.isoformat(sep=" ") if r.end_time else None,
                "reason": r.reason,
                "status": r.status,
                "approval_comment": r.approval_comment,
                "approval_time": r.approval_time.isoformat(sep=" ") if r.approval_time else None,
                "create_time": r.create_time.isoformat(sep=" ") if r.create_time else None,
            }
            for r in rows
        ],
    }


# ============================================================
# 学生自定义提醒（如“明天早上提醒我交材料”）
# ============================================================
def custom_reminder_to_dict(db: Session, r: StudentCustomReminder) -> dict[str, Any]:
    student = db.get(StudentInfo, r.student_id)
    user = db.get(SysUser, student.user_id) if student else None
    return {
        "id": r.id,
        "student_id": r.student_id,
        "student_name": user.real_name if user else "",
        "title": r.title,
        "remind_at": r.remind_at.isoformat(sep=" ") if r.remind_at else None,
        "timezone": r.timezone, "local_time": schedule.local(r.remind_at, r.timezone).isoformat(sep=" "),
        "repeat_rule": r.repeat_rule,
        "source": r.source,
        "status": r.status,
        "status_label": CUSTOM_REMINDER_STATUS.get(r.status, r.status),
        "sent_at": r.sent_at.isoformat(sep=" ") if r.sent_at else None,
        "related_id": r.related_id,
        "create_time": r.create_time.isoformat(sep=" ") if r.create_time else None,
    }


def create_custom_reminder(
    db: Session,
    student: StudentInfo,
    *,
    title: str,
    remind_at: Any,
    repeat_rule: str = "once",
    timezone: str = schedule.HOME,
    source: str = "custom",
    related_id: int | None = None,
    operator_id: int | str | None = None,
) -> dict[str, Any]:
    title = (title or "").strip()
    if not title:
        raise ApiError("提醒标题不能为空", code=4001, http_status=400)
    if isinstance(remind_at,str) and ":" not in remind_at:
        raise ApiError("请提供具体提醒时刻", http_status=400)
    dt = remind_at if isinstance(remind_at, datetime) else _parse_dt(remind_at, field="remind_at")
    if repeat_rule not in schedule.FREQUENCY or timezone not in schedule.ZONES.values():
        raise ApiError("请核对时区和重复规则", http_status=400)
    if repeat_rule == "weekdays" and schedule.local(dt, timezone).weekday() >= 5:
        raise ApiError("工作日首次提醒应在周一至周五", http_status=400)
    existing = db.scalar(select(StudentCustomReminder).filter_by(student_id=student.id,
        title=title[:255], remind_at=dt, repeat_rule=repeat_rule, timezone=timezone, status="pending", source=source))
    if existing:
        return custom_reminder_to_dict(db, existing)
    if dt <= now():
        raise ApiError("提醒时间必须晚于当前时间", code=4001, http_status=400)
    audit_write_or_raise(
        operator_id or student.user_id,
        "student_custom_reminder",
        "StudentCustomReminder",
        {"student_id": student.id, "title": title, "remind_at": dt.isoformat(), "repeat_rule": repeat_rule},
    )
    r = StudentCustomReminder(
        student_id=student.id,
        title=title[:255],
        remind_at=dt,
        repeat_rule=repeat_rule, timezone=timezone,
        source=source,
        status="pending",
        related_id=related_id,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return custom_reminder_to_dict(db, r)


def list_custom_reminders(
    db: Session,
    user: AuthUser,
    *,
    student_id: int | None = None,
    include_done: bool = True,
) -> list[dict[str, Any]]:
    if user.is_student:
        student = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if student is None:
            raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
        stmt = select(StudentCustomReminder).where(StudentCustomReminder.student_id == student.id)
    else:
        accessible = accessible_student_ids(db, user)
        stmt = select(StudentCustomReminder)
        if student_id is not None:
            student = db.get(StudentInfo, student_id)
            if student is None or not can_access_student(db, user, student):
                raise ApiError("无权访问该学生数据", code=4001, http_status=403)
            stmt = stmt.where(StudentCustomReminder.student_id == student.id)
        elif accessible:
            stmt = stmt.where(StudentCustomReminder.student_id.in_(accessible))
        else:
            stmt = stmt.where(StudentCustomReminder.student_id.in_([-1]))
    if not include_done:
        stmt = stmt.where(StudentCustomReminder.status == "pending")
    rows = db.scalars(
        stmt.order_by(StudentCustomReminder.remind_at.asc(), StudentCustomReminder.id.asc())
    ).all()
    return [custom_reminder_to_dict(db, r) for r in rows]


def cancel_custom_reminder(db: Session, user: AuthUser, reminder_id: int, *, expected=None) -> dict[str, Any]:
    r = db.get(StudentCustomReminder, reminder_id, with_for_update=True, populate_existing=True)
    if r is None:
        raise ApiError("提醒不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, r.student_id)
    if student is None:
        raise ApiError("提醒关联的学生不存在", code=4001, http_status=404)
    if not (user.is_student and student.user_id == user.id) and not (
        user.is_staff and can_access_student(db, user, student)
    ):
        raise ApiError("无权操作该提醒", code=4001, http_status=403)
    audit_write_or_raise(
        user.id, "student_custom_reminder", "StudentCustomReminder", {"reminder_id": r.id, "action": "cancel"}
    )
    if r.status != "pending" or expected and r.remind_at.isoformat(sep=" ") != expected:
        raise ApiError("提醒状态或时间已变化，请重新核对", http_status=409)
    r.status = "cancelled"
    db.add(r)
    db.commit()
    db.refresh(r)
    return custom_reminder_to_dict(db, r)


def scan_custom_reminders(db: Session, *, current: datetime | None = None) -> dict[str, Any]:
    """扫描到期自定义提醒（含考试倒计时提醒）并推送学生。"""
    current = current or now()
    rows = db.scalars(
        select(StudentCustomReminder)
        .where(
            StudentCustomReminder.status == "pending",
            StudentCustomReminder.remind_at <= current,
        )
        .order_by(StudentCustomReminder.id.asc())
    ).all()
    sent = 0
    for r in rows:
        student = db.get(StudentInfo, r.student_id)
        if student is None:
            continue
        claimed = db.execute(update(StudentCustomReminder).where(
            StudentCustomReminder.id == r.id, StudentCustomReminder.status == "pending",
            StudentCustomReminder.remind_at == r.remind_at).values(status="sending"))
        db.commit()
        if not claimed.rowcount:
            continue
        res = notify_send(
            db,
            user_id=student.user_id,
            notification_type="custom_reminder",
            title=f"⏰ 提醒：{r.title}",
            content=f"你设置的提醒已到时间：{r.title}。记得按时完成，需要帮助随时叫齐镁助手。",
            target_url="/qimei/?view=academic",
            channels=["system"],
            related_type="student_custom_reminder",
            related_id=r.id,
        )
        if res.get("send_status") == "sent":
            sent += 1
            r.sent_at = current
            if r.repeat_rule in ("daily", "weekdays"):
                following = schedule.next_at(r.remind_at, r.timezone, r.repeat_rule, current)
                r.status = "pending" if following else "unknown"
                if following:
                    r.remind_at = following
            else:
                r.status = "sent"
        else:
            r.status = "unknown"
        db.add(r)
    if rows:
        db.commit()
    return {"at": current.isoformat(sep=" "), "due": len(rows), "sent": sent}


# ============================================================
# 考试/考务申请
# ============================================================
def exam_application_to_dict(db: Session, a: StudentExamApplication) -> dict[str, Any]:
    student = db.get(StudentInfo, a.student_id)
    user = db.get(SysUser, student.user_id) if student else None
    return {
        "id": a.id,
        "student_id": a.student_id,
        "student_name": user.real_name if user else "",
        "country": a.country,
        "exam_name": a.exam_name,
        "exam_type": a.exam_type,
        "official_registration_verified": False,
        "exam_date": a.exam_date.isoformat() if a.exam_date else None,
        "exam_location": a.exam_location,
        "notes": a.notes,
        "status": a.status,
        "status_label": EXAM_APPLICATION_STATUS.get(a.status, a.status),
        "source": a.source,
        "create_time": a.create_time.isoformat(sep=" ") if a.create_time else None,
        "update_time": a.update_time.isoformat(sep=" ") if a.update_time else None,
    }


def _parse_date(value: Any) -> date | None:
    if value in (None, "", "无", "没有", "暂无", "不确定"):
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text_value = str(value).strip().replace("/", "-").replace("年", "-").replace("月", "-").replace("日", "")
    try:
        return date.fromisoformat(text_value[:10])
    except ValueError:
        return None


def create_exam_application(
    db: Session,
    student: StudentInfo,
    *,
    country: str,
    exam_name: str,
    exam_date: Any = None,
    exam_location: str | None = None,
    notes: str | None = None,
    exam_type: str | None = None,
    source: str = "chat",
    operator_id: int | str | None = None,
) -> dict[str, Any]:
    """创建考试/考务申请，并按考试日期自动设置考前 3 天 / 1 天提醒。"""
    country = (country or "").strip()
    exam_name = (exam_name or "").strip()
    if not country or not exam_name:
        raise ApiError("考试申请需要国家与考试名称", code=4001, http_status=400)
    date_value = _parse_date(exam_date)
    if (exam_date and not date_value) or date_value and date_value < now().date():
        raise ApiError("请填写有效的考试日期",http_status=400)
    db.scalar(select(StudentInfo.id).where(StudentInfo.id == student.id).with_for_update())
    existing = db.scalar(select(StudentExamApplication).filter_by(student_id=student.id, country=country,
        exam_name=exam_name, exam_date=date_value, exam_location=(exam_location or "").strip() or None)
        .where(StudentExamApplication.status.notin_(("cancelled","rejected"))).with_for_update())
    if existing:
        return {**exam_application_to_dict(db, existing), "duplicate": True,
                "reminders": [custom_reminder_to_dict(db,r) for r in _exam_reminders(db, existing)]}
    audit_write_or_raise(
        operator_id or student.user_id,
        "student_exam_application",
        "StudentExamApplication",
        {"student_id": student.id, "country": country, "exam_name": exam_name, "exam_date": date_value.isoformat() if date_value else None},
    )
    app_row = StudentExamApplication(
        student_id=student.id,
        country=country,
        exam_name=exam_name,
        exam_type=exam_type,
        exam_date=date_value,
        exam_location=(exam_location or "").strip() or None,
        notes=notes,
        status="submitted",
        source=source,
    )
    db.add(app_row)
    db.flush()

    reminders = _create_countdown(db, app_row)

    handover = None
    try:
        from services import psych_service

        handover = psych_service.open_handover(
            db,
            student,
            source_type="exam_apply",
            reason=f"学生申请{country}·{exam_name}考试，请协助确认报名条件与后续流程",
            detail=f"考试日期：{date_value.isoformat() if date_value else '未确定'}；考点：{exam_location or '未确定'}；备注：{notes or '无'}",
            operator_id=operator_id or student.user_id,
        )
    except Exception:  # noqa: BLE001
        logger.exception("exam apply handover failed")
    db.commit()
    db.refresh(app_row)
    # 通知学生：申请已登记
    if handover is not None:
        notify_send(
            db,
            user_id=student.user_id,
            notification_type="exam_application_created",
            title=f"考试申请已提交：{country}·{exam_name}",
            content=(
                f"你的{country}·{exam_name}考试申请已登记。"
                + ("已向负责人发送通知。" if handover.get("notified") else "未确认通知送达，请直接联系顾问。")
                + (f"已设置 {len(reminders)} 条考前提醒，正式报名以考点为准。" if date_value else "")
            ),
            target_url="/qimei/?view=academic",
            channels=["system"],
            related_type="student_exam_application",
            related_id=app_row.id,
        )
        db.commit()
    out = exam_application_to_dict(db, app_row)
    out["reminders"] = reminders
    out["handover"] = handover
    return out


def list_exam_applications(
    db: Session,
    user: AuthUser,
    *,
    student_id: int | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    if user.is_student:
        student = db.scalar(select(StudentInfo).where(StudentInfo.user_id == user.id))
        if student is None:
            raise ApiError("当前账号未关联学生档案", code=4001, http_status=403)
        stmt = select(StudentExamApplication).where(StudentExamApplication.student_id == student.id)
    else:
        accessible = accessible_student_ids(db, user)
        stmt = select(StudentExamApplication)
        if student_id is not None:
            s = db.get(StudentInfo, student_id)
            if s is None or not can_access_student(db, user, s):
                raise ApiError("无权访问该学生数据", code=4001, http_status=403)
            stmt = stmt.where(StudentExamApplication.student_id == s.id)
        elif accessible:
            stmt = stmt.where(StudentExamApplication.student_id.in_(accessible))
        else:
            stmt = stmt.where(StudentExamApplication.student_id.in_([-1]))
    if status:
        stmt = stmt.where(StudentExamApplication.status == status)
    rows = db.scalars(stmt.order_by(StudentExamApplication.id.desc())).all()
    items = [exam_application_to_dict(db, r) for r in rows]
    return {"items": items, "total": len(items)}


def update_exam_application_status(
    db: Session, user: AuthUser, application_id: int, *, status: str, notes: str | None = None
) -> dict[str, Any]:
    if status not in EXAM_APPLICATION_STATUS:
        raise ApiError("status 不合法", code=4001, http_status=400)
    row = db.get(StudentExamApplication, application_id)
    if row is None:
        raise ApiError("申请不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, row.student_id)
    if student is None or not can_access_student(db, user, student):
        raise ApiError("无权操作该申请", code=4001, http_status=403)
    audit_write_or_raise(
        user.id,
        "student_exam_application",
        "StudentExamApplication",
        {"application_id": row.id, "status": status},
    )
    if status in ("rejected","cancelled"):
        for r in _exam_reminders(db,row):
            r.status = "cancelled"
    row.status = status
    if notes is not None:
        row.notes = notes
    row.update_time = now()
    db.add(row)
    db.commit()
    db.refresh(row)
    return exam_application_to_dict(db, row)


def _exam_reminders(db, row):
    return db.scalars(select(StudentCustomReminder).filter_by(
        student_id=row.student_id, source="exam", related_id=row.id, status="pending").with_for_update()).all()


def _create_countdown(db, app_row):
    date_value, country, exam_name = app_row.exam_date, app_row.country, app_row.exam_name
    reminders: list[dict[str, Any]] = []
    if date_value is not None:
        base = datetime(date_value.year, date_value.month, date_value.day, 9, 0, 0)
        for days_before in (3, 1):
            remind_at = base - timedelta(days=days_before)
            if remind_at <= now():
                continue
            title = f"考试倒计时：{country}·{exam_name} 还有 {days_before} 天"
            r = StudentCustomReminder(
                student_id=app_row.student_id,
                title=title,
                remind_at=remind_at,
                repeat_rule="once",
                source="exam",
                status="pending",
                related_id=app_row.id,
            )
            db.add(r)
            db.flush()
            reminders.append(custom_reminder_to_dict(db, r))

    return reminders


def change_exam(db, user, key, new_date):
    if not user.is_student:
        raise ApiError("仅本人可修改登记", http_status=403)
    # 与新建登记保持同一锁顺序，防止同一学生同时新建和改期。
    from deps import require_own_student
    student = require_own_student(db, user)
    db.scalar(select(StudentInfo.id).where(StudentInfo.id == student.id).with_for_update())
    row = db.get(StudentExamApplication, key, with_for_update=True, populate_existing=True)
    if not row or row.student_id != student.id:
        raise ApiError("仅本人可修改登记", http_status=403)
    if new_date is None and row.status == "cancelled":
        return exam_application_to_dict(db, row)
    day = _parse_date(new_date)
    if new_date is not None and (not day or day < now().date()):
        raise ApiError("请提供新的有效考试日期", http_status=400)
    if row.status != "submitted":
        raise ApiError("登记已处理，需联系负责人核实", http_status=409)
    if day is not None and day == row.exam_date:
        return exam_application_to_dict(db,row)
    if day and db.scalar(select(StudentExamApplication.id).filter_by(
            student_id=row.student_id, country=row.country, exam_name=row.exam_name,
            exam_location=row.exam_location, exam_date=day).where(
                StudentExamApplication.id != key,
                StudentExamApplication.status.notin_(("cancelled", "rejected"))).with_for_update()):
        raise ApiError("目标日期已有同一考试登记，原登记及提醒未变动", http_status=409)
    audit_write_or_raise(user.id, "student_exam_application","StudentExamApplication",
                         {"application_id":key, "new_date":str(day) if day else None})
    for r in _exam_reminders(db,row):
        r.status = "cancelled"
    if day:
        row.exam_date = day
        _create_countdown(db,row)
    else:
        row.status = "cancelled"
    db.commit()
    return exam_application_to_dict(db,row)
