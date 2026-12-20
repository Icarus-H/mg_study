"""心理关怀（M4-02）与心理高危预警（M4-10）核心服务。"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from clients import AuditError, audit_write_or_raise, llm_invoke, notify_send
from config import settings
from deps import AuthUser, can_access_student, require_own_student
from exceptions import ApiError
from models import (
    ApplicationProgress,
    EmotionKnowledge,
    StudentGuardianAuthorization,
    StudentHighRiskAlert,
    StudentHumanHandover,
    StudentNotifyOutbox,
    StudentInfo,
    StudentPsychAlert,
    StudentPsychProfile,
    StudentPsychRecord,
    SysRole,
    SysUser,
    WellbeingContent,
)
from services import assistant_policy as policy
from services import refund_service
from utils import now, today

logger = logging.getLogger("qimei.psych")

# ============================================================
# 词典与常量
# ============================================================
CRISIS_KEYWORDS = [
    "自杀", "轻生", "不想活", "活着没意思", "活着好累", "想死", "去死", "死了算了",
    "结束生命", "结束自己", "自残", "割腕", "跳楼", "安眠药", "离开这个世界",
    "活不下去", "撑不下去", "不想继续活",
]
DEPRESS_KEYWORDS = [
    "低落", "难过", "伤心", "绝望", "崩溃", "没希望", "抑郁", "孤独", "想哭", "哭了",
    "提不起劲", "撑不住", "没意思", "没动力", "迷茫", "失败", "丢脸", "自卑",
]
ANXIETY_KEYWORDS = [
    "焦虑", "紧张", "害怕", "担心", "压力", "慌", "睡不着", "失眠", "心悸",
    "喘不过气", "考不好", "挂科", "来不及",
]
FATIGUE_KEYWORDS = ["累", "疲惫", "好困", "熬夜", "熬不住", "精力不足"]
POSITIVE_KEYWORDS = [
    "开心", "高兴", "谢谢", "不错", "挺好", "顺利", "放松", "满意", "期待", "加油",
    "有进步", "解决了",
]
SEVERE_KEYWORDS = ["绝望", "崩溃", "撑不住", "没希望", "活着好累"]

RISK_LABELS = {"low": "低风险", "medium": "中风险", "high": "高风险"}
PSYCH_RESOURCES = [policy.emergency("")]
AI_NOTICE = "AI 无法替代专业咨询或紧急救援。紧急情况下请直接联系当地紧急服务。"

BUSINESS_RISK_RULES: dict[str, dict[str, Any]] = {
    "refund": {
        "prefix": "高危风险识别（退费/退单意图）",
        "keywords": ["退费", "退单", "退钱", "退款", "退课", "不想学了", "不学了", "退掉"],
        "label": "退费/退单",
    },
    "dropout": {
        "prefix": "高危风险识别（退学/辍学意图）",
        "keywords": ["退学", "辍学", "不读了", "放弃读", "休学", "不想上学", "不念了"],
        "label": "退学/辍学",
    },
    "family_bankruptcy": {
        "prefix": "高危风险识别（家庭重大变故/经济困难）",
        "keywords": ["破产", "家里没钱", "交不起", "家庭变故", "家里出事", "负债", "还不上", "断了收入"],
        "label": "家庭重大变故/经济困难",
    },
}

RISK_ORDER = {"low": 0, "medium": 1, "high": 2}
STAGE_NONE = "none"


def _max_risk(a: str | None, b: str | None) -> str:
    a = a or "low"
    b = b or "low"
    return a if RISK_ORDER.get(a, 0) >= RISK_ORDER.get(b, 0) else b


# ============================================================
# 情绪分析（规则版；真实 LLM 可通过 clients.llm_invoke 接入）
# ============================================================
def analyze_emotion(content: str, db: Any = None) -> dict[str, Any]:
    """基于情绪知识库做关键词+程度分级判断（规则可解释，后台可维护词表）。"""
    return _emotion_kb_analyze(policy.risk_text(content), db)


def build_suggestions(tag: str, risk: str) -> list[str]:
    common = [
        "把当下最让你困扰的一件事写下来，或和信任的朋友、家人聊一聊。",
        "保持规律作息，适当运动（散步、拉伸 10~20 分钟），有助于缓解情绪波动。",
    ]
    if risk == "high":
        return [
            "如有紧急危险，请立即联系当地紧急服务，不要等待系统回复。",
            "如果你身边有能陪伴的人，请现在告诉对方你需要陪伴，不要独自承受。",
        ]
    if risk == "medium":
        return [
            "建议预约学校心理中心或班主任进行一次面对面谈话，把最近的压力说出来。",
            "可以试试“4-7-8 呼吸法”或每天 10 分钟正念呼吸，帮助降低焦虑水平。",
            "如果睡眠、食欲持续受影响超过两周，请及时寻求专业心理咨询帮助。",
        ] + common
    if tag in ("积极", "平稳"):
        return [
            "你的状态总体不错，继续保持规律作息和适度运动。",
            "有情绪波动时随时可以来找我聊聊，也可以预约学校心理老师。",
        ]
    return common


def detect_business_risks(content: str, *, refund_level=None) -> list[dict[str, Any]]:
    text = content or ""
    hits: list[dict[str, Any]] = []
    for risk_type, rule in BUSINESS_RISK_RULES.items():
        subject = text.replace("退学费", "退款") if risk_type == "dropout" else text
        matched = [k for k in rule["keywords"] if k in subject]
        personal = bool(matched and policy.business_request(subject, matched))
        if risk_type == "refund":
            decision = refund_level or refund_service.level(text)
            if decision:
                personal = decision == "high"
        if personal:
            reason = f"学生提出{rule['label']}相关诉求，请核实。"
            hits.append(
                {
                    "risk_type": risk_type,
                    "label": rule["label"],
                    "prefix": rule["prefix"],
                    "keywords": matched,
                    "reason": reason,
                    "evidence": "",
                }
            )
    return hits


# ============================================================
# 画像与记录
# ============================================================
def _week_start() -> str:
    d = today()
    return (d - timedelta(days=d.weekday())).isoformat()


def get_or_create_profile(db: Session, student_id: int) -> StudentPsychProfile:
    profile = db.scalar(
        select(StudentPsychProfile).where(StudentPsychProfile.student_id == student_id)
    )
    if profile is None:
        profile = StudentPsychProfile(student_id=student_id, risk_level="low")
        db.add(profile)
        db.flush()
    return profile


def update_profile(
    db: Session,
    student_id: int,
    analysis: dict[str, Any],
    *,
    force_high: bool = False,
) -> StudentPsychProfile:
    profile = get_or_create_profile(db, student_id)
    tag = analysis["emotion_tag"]
    score = int(analysis["emotion_score"])
    risk = "high" if force_high else analysis["risk_level"]
    profile.latest_emotion_tag = tag
    profile.emotion_score = score
    profile.emotion_degree = analysis.get("emotion_degree") or _degree_from_severity(
        int(analysis.get("severity") or 0)
    )
    profile.last_interaction_time = now()
    profile.risk_level = _max_risk(profile.risk_level if force_high else "low", risk)
    if force_high:
        profile.risk_level = "high"

    ws = _week_start()
    summary = profile.weekly_summary if isinstance(profile.weekly_summary, dict) else {}
    if summary.get("week_start") != ws:
        summary = {"week_start": ws, "interactions": 0, "score_sum": 0, "tags": {}}
    summary["interactions"] = int(summary.get("interactions", 0)) + 1
    summary["score_sum"] = int(summary.get("score_sum", 0)) + score
    tags = summary.get("tags") or {}
    tags[tag] = int(tags.get(tag, 0)) + 1
    summary["tags"] = tags
    summary["avg_score"] = round(summary["score_sum"] / max(summary["interactions"], 1), 1)
    summary["updated_at"] = now().isoformat(timespec="seconds")
    profile.weekly_summary = summary
    db.add(profile)
    return profile


def add_record(
    db: Session,
    student_id: int,
    content: str,
    analysis: dict[str, Any],
    *,
    source: str = "chat",
    session_id: int | None = None,
    message_id: int | None = None,
) -> StudentPsychRecord:
    rec = StudentPsychRecord(
        student_id=student_id,
        emotion_tag=analysis["emotion_tag"],
        emotion_score=int(analysis["emotion_score"]),
        emotion_degree=analysis.get("emotion_degree")
        or _degree_from_severity(int(analysis.get("severity") or 0)),
        source=source,
        session_id=session_id,
        message_id=message_id,
        interaction_content=(content or "")[:4000],
        trigger_keywords=analysis["keywords"] or None,
        record_date=today(),
    )
    db.add(rec)
    db.flush()
    return rec


# ============================================================
# 预警创建（心理 / 业务）
# ============================================================
def _pending_psych_alert(db: Session, student_id: int, prefix: str) -> StudentPsychAlert | None:
    rows = db.scalars(
        select(StudentPsychAlert).where(
            StudentPsychAlert.student_id == student_id,
            StudentPsychAlert.status == "pending",
        ).order_by(StudentPsychAlert.id.desc())
    ).all()
    for row in rows:
        if (row.trigger_reason or "").startswith(prefix):
            return row
    return None


def _crisis_insert_evidence(student: StudentInfo, operator_id: int | str, table: str, **fields) -> dict:
    """仅提交拟新增记录的必要事实。新记录尚无主键，自动触发也不等于本人确认。"""
    return {
        "student_id": student.id,
        "scope": {"table": table, "action": "insert", "max_rows": 1, "student_id": student.id},
        "permission_check": {
            "operator_is_student_owner": type(operator_id) is int and operator_id == student.user_id,
        },
        "confirmation": {"confirmed": False, "source": "automated_risk_detection"},
        "before": None,
        "after": {"status": "pending", **fields},
    }


def create_psych_alert_if_needed(
    db: Session,
    student: StudentInfo,
    reason: str,
    prefix: str,
    *,
    operator_id: int | str,
    risk_level: str = "high",
) -> tuple[StudentPsychAlert | None, bool]:
    existing = _pending_psych_alert(db, student.id, prefix)
    if existing is not None:
        return existing, False
    audit_write_or_raise(
        operator_id,
        "student_psych_alert",
        "StudentPsychAlert",
        _crisis_insert_evidence(student, operator_id, "student_psych_alert", risk_level=risk_level),
    )
    alert = StudentPsychAlert(
        student_id=student.id,
        trigger_reason=reason,
        risk_level=risk_level,
        status="pending",
        teacher_id=student.class_teacher_id,
        is_false_positive=0,
    )
    db.add(alert)
    db.flush()
    return alert, True


def _pending_business_alert(
    db: Session, student_id: int, risk_type: str
) -> StudentHighRiskAlert | None:
    rows = db.scalars(
        select(StudentHighRiskAlert).where(
            StudentHighRiskAlert.student_id == student_id,
            StudentHighRiskAlert.risk_type == risk_type,
            StudentHighRiskAlert.status == "pending",
        ).order_by(StudentHighRiskAlert.id.desc())
    ).all()
    return rows[0] if rows else None


def create_business_alert_if_needed(
    db: Session,
    student: StudentInfo,
    risk: dict[str, Any],
    *,
    operator_id: int | str,
) -> tuple[StudentHighRiskAlert, bool]:
    existing = _pending_business_alert(db, student.id, risk["risk_type"])
    if existing is not None:
        return existing, False
    audit_write_or_raise(
        operator_id,
        "student_high_risk_alert",
        "StudentHighRiskAlert",
        {"student_id": student.id, "risk_type": risk["risk_type"], "reason": risk["reason"]},
    )
    alert = StudentHighRiskAlert(
        student_id=student.id,
        risk_type=risk["risk_type"],
        risk_level="high",
        trigger_reason=risk["reason"],
        evidence_message=(risk.get("evidence") or "")[:500],
        status="pending",
        teacher_id=student.class_teacher_id,
        notified=0,
        source="chat",
    )
    db.add(alert)
    db.flush()
    return alert, True


def notify_teacher_of_high_risk(
    db: Session,
    student: StudentInfo,
    reasons: list[str],
    *,
    related_id: int | None = None,
) -> dict[str, Any]:
    """通知人工接收人：负责老师优先，无老师时通知负责顾问（申请进度 handler_id）。"""
    target, role = resolve_handover_target(db, student)
    if target is None:
        return {"send_status": "skipped", "reason": "学生未配置老师/顾问，未发送通知"}
    user = db.get(SysUser, student.user_id)
    name = user.real_name if user else f"学生{student.id}"
    role_label = {"teacher": "负责老师", "consultant": "负责顾问", "manager": "管理员/经理"}.get(role or "", "负责人员")
    title = f"【高危预警】{name} 需要人工介入（已转{role_label}）"
    content = "系统检测到以下高危信号，请尽快登录齐镁工作台查看并跟进：\n" + "\n".join(
        f"- {r}" for r in reasons
    )
    res = notify_send(
        db,
        user_id=target.id,
        notification_type="high_risk_alert",
        title=title,
        content=content,
        target_url="/qimei/?view=risk",
        channels=["system"],
        related_type="student",
        related_id=related_id or student.id,
    )
    res["target_id"] = target.id
    res["target_role"] = role
    return res


def _dispatch_support(db, row):
    refund = refund_service.alert_id(row) is not None
    return notify_send(
        db, user_id=row.handover_user_id, notification_type="refund_alert" if refund else "human_handover",
        title="有高优先级服务诉求待接单" if refund else "有新的学生服务请求",
        content="请登录受控工作区，核实并接单。",
        target_url=f"/qimei/?view=risk&handover_id={row.id}", channels=["system"],
        related_type="student_human_handover", related_id=row.id, track_acceptance=True,
        urgent=row.source_type == "psych_crisis",
    )


def _notify_student_started(db, student, handover_id, role, target_name):
    """仅当本次工作人员通知真实发送成功时调用，读取历史回执时不补发。"""
    try:
        notify_send(
            db, user_id=student.user_id, notification_type="human_handover_started",
            title="已为你转接人工支持",
            content=(
                f"已向{'负责老师' if role == 'teacher' else '负责顾问/老师'}"
                f"（{target_name or '工作人员'}）发送通知，尚未确认接单。"
                "如有紧急危险，请立即联系当地紧急服务。"
            ),
            target_url="/qimei/?view=chat", channels=["system"],
            related_type="student_human_handover", related_id=handover_id,
        )
    except Exception:  # noqa: BLE001
        logger.exception("notify student handover failed")


def _pending_support(db, student, alert, operator_id):
    """仅重试中心明确未受理的原单，超时、结果不明和已接单均不重发。"""
    row = db.scalar(select(StudentHumanHandover).where(
        StudentHumanHandover.student_id == student.id,
        StudentHumanHandover.source_type == "psych_crisis",
        StudentHumanHandover.reason.startswith(alert.trigger_reason, autoescape=True),
    ).order_by(StudentHumanHandover.id.desc()).limit(1).with_for_update()
        .execution_options(populate_existing=True))
    if row is None or row.create_time < alert.create_time:
        return None
    if row.status == "closed":
        # 转接已结束不代表预警已结案。新的高危消息需要重新审计并派发新单。
        return {"status": "closed", "notified": False}
    receipt = db.scalar(select(StudentNotifyOutbox).where(
        StudentNotifyOutbox.notification_type == "human_handover",
        StudentNotifyOutbox.related_type == "student_human_handover",
        StudentNotifyOutbox.related_id == row.id,
        StudentNotifyOutbox.user_id == row.handover_user_id,
    ).order_by(StudentNotifyOutbox.id.desc()).limit(1).with_for_update())
    state = "unassigned" if row.handover_user_id is None else "unknown"
    if receipt:
        state = "simulation" if receipt.is_mock else receipt.status
    if row.status == "pending" and state in ("not_accepted", "unassigned") and not settings.mock_base_services:
        target, role = resolve_handover_target(db, student)
        if target is not None and row.handover_user_id in (None, target.id):
            try:
                audit_write_or_raise(operator_id, "student_human_handover", "StudentHumanHandover",
                                     {"handover_id": row.id, "handover_user_id": target.id,
                                      "source_type": "psych_crisis", "action": "retry_notification"})
            except AuditError:
                logger.warning("handover retry blocked by audit")
            else:
                row.handover_user_id, row.handover_role = target.id, role
                alert.handover_user_id, alert.handover_role = target.id, role
                alert.teacher_id, alert.handover_at = target.id, now()
                db.flush()
                sent = _dispatch_support(db, row)
                state = "simulation" if sent.get("is_mock") else sent["send_status"]
                if state == "sent":
                    _notify_student_started(db, student, row.id, role, target.real_name)
    return {"handover_id": row.id, "status": row.status, "dispatch_status": state,
            "target_role": row.handover_role, "notified": state == "sent"}


def process_high_risk(
    db: Session,
    student: StudentInfo,
    content: str,
    analysis: dict[str, Any],
    *,
    operator_id: int | str,
    refund_level=None,
    status_only=False,
) -> dict[str, Any]:
    """按聊天内容触发心理/业务高危预警，返回触发详情（含是否新建）。"""
    business_risks = detect_business_risks(content, refund_level=refund_level)
    result: dict[str, Any] = {
        "business_risks": [r["risk_type"] for r in business_risks],
        "psych_alert_id": None,
        "business_alert_ids": [],
        "new_psych_alert": False,
        "new_business_alerts": False,
        "notified": False,
        "triggered": False,
    }

    primary_prefix: str | None = None
    primary_reason: str | None = None
    is_crisis = analysis.get("emotion_tag") == "危机" or bool(analysis.get("is_crisis"))
    if analysis["risk_level"] == "high":
        if is_crisis:
            primary_prefix = "高危风险识别（自杀/自伤危机信号）"
            primary_reason = (
                f"{primary_prefix}：请立即核实学生安全情况。"
                f"（情绪程度：{analysis.get('emotion_degree') or '重度'}，关键词：{','.join(analysis.get('keywords') or [])}）"
            )
        else:
            primary_prefix = "高危风险识别（情绪危机信号）"
            primary_reason = (
                f"{primary_prefix}：学生情绪评分 {analysis['emotion_score']} 分"
                f"（{analysis['emotion_tag']}·{analysis.get('emotion_degree') or '重度'}），触发高危预警"
            )

    if (not primary_prefix and len(business_risks) == 1 and business_risks[0]["risk_type"] == "refund"):
        handover = refund_service.dispatch(db, student, business_risks[0], operator_id, status_only=status_only)
        result.update(triggered=bool(handover), handover=handover, notified=bool(handover and handover["notified"]))
        if not handover:
            result["business_risks"] = []
        return result

    new_business_alerts: list[StudentHighRiskAlert] = []
    if business_risks:
        for risk in business_risks:
            alert, created = create_business_alert_if_needed(
                db, student, risk, operator_id=operator_id
            )
            result["business_alert_ids"].append(alert.id)
            if created:
                new_business_alerts.append(alert)
                result["new_business_alerts"] = True

    psych_alert: StudentPsychAlert | None = None
    if primary_prefix and primary_reason:
        psych_alert, created = create_psych_alert_if_needed(
            db, student, primary_reason, primary_prefix, operator_id=operator_id
        )
        result["psych_alert_id"] = psych_alert.id if psych_alert else None
        result["new_psych_alert"] = created
        result["triggered"] = True
    elif business_risks:
        result["triggered"] = True

    should_notify = result["new_psych_alert"] or result["new_business_alerts"] or any(
        a.notified == 0 for a in new_business_alerts
    )
    # 已存在的待跟进业务预警若之前通知失败，也重试通知
    if not should_notify and business_risks:
        for risk in business_risks:
            existing = _pending_business_alert(db, student.id, risk["risk_type"])
            if existing is not None and existing.notified == 0:
                should_notify = True
                break
    if not should_notify and psych_alert is not None:
        handover = _pending_support(db, student, psych_alert, operator_id)
        should_notify = bool(handover and handover["status"] == "closed")
        result["handover"] = handover
        result["notified"] = bool(handover and handover["notified"])
    if should_notify:
        reasons: list[str] = []
        if psych_alert is not None:
            reasons.append(psych_alert.trigger_reason)
        for a in new_business_alerts:
            reasons.append(f"[{a.risk_type}] {a.trigger_reason}")
        if not reasons:
            for risk in business_risks:
                reasons.append(risk["reason"])
        reasons = list(dict.fromkeys(reasons))
        source_type = "psych_crisis" if psych_alert else "business_risk"
        handover = open_handover(
            db,
            student,
            source_type=source_type,
            reason="；".join(reasons)[:2000],
            detail=None,
            operator_id=operator_id,
        )
        result["handover"] = handover
        result["notified"] = bool(handover.get("notified"))
        if psych_alert is not None:
            psych_alert.handover_user_id = handover.get("target_id")
            psych_alert.handover_role = handover.get("target_role")
            psych_alert.handover_at = now()
            psych_alert.teacher_id = handover.get("target_id") or student.class_teacher_id
            psych_alert.emotion_degree = analysis.get("emotion_degree")
            db.add(psych_alert)
        if result["notified"]:
            for risk in business_risks:
                existing = _pending_business_alert(db, student.id, risk["risk_type"])
                if existing is not None:
                    existing.notified = 1
                    if handover.get("target_id"):
                        existing.teacher_id = handover["target_id"]
                    db.add(existing)
            _notify_student_started(db, student, handover["handover_id"],
                                    handover.get("target_role"), handover.get("target_name"))
    db.flush()
    return result


# ============================================================
# 教师端查询与跟进
# ============================================================
def accessible_students(db: Session, user: AuthUser) -> list[StudentInfo]:
    students = db.scalars(select(StudentInfo).order_by(StudentInfo.id)).all()
    if user.is_manager or user.is_admin:
        return list(students)
    return [s for s in students if can_access_student(db, user, s)]


def alert_to_dict(db: Session, alert: StudentPsychAlert) -> dict[str, Any]:
    student = db.get(StudentInfo, alert.student_id)
    user = db.get(SysUser, student.user_id) if student else None
    teacher = db.get(SysUser, alert.teacher_id) if alert.teacher_id else None
    return {
        "id": alert.id,
        "student_id": alert.student_id,
        "student_name": user.real_name if user else "",
        "class_teacher_id": student.class_teacher_id if student else None,
        "class_teacher_name": teacher.real_name if teacher else None,
        "trigger_reason": alert.trigger_reason,
        "risk_level": alert.risk_level,
        "risk_label": RISK_LABELS.get(alert.risk_level, alert.risk_level),
        "status": alert.status,
        "is_false_positive": bool(getattr(alert, "is_false_positive", 0)),
        "emotion_degree": getattr(alert, "emotion_degree", None),
        "handover_user_id": getattr(alert, "handover_user_id", None),
        "handover_role": getattr(alert, "handover_role", None),
        "handover_at": alert.handover_at.isoformat(sep=" ") if getattr(alert, "handover_at", None) else None,
        "follow_record": alert.follow_record,
        "resolved_time": alert.resolved_time.isoformat(sep=" ") if alert.resolved_time else None,
        "create_time": alert.create_time.isoformat(sep=" ") if alert.create_time else None,
        "update_time": (alert.resolved_time or alert.create_time).isoformat(sep=" ")
        if (alert.resolved_time or alert.create_time)
        else None,
    }


def list_psych_alerts(
    db: Session,
    user: AuthUser,
    *,
    status: str | None = None,
    risk_level: str | None = None,
    student_id: int | None = None,
) -> list[dict[str, Any]]:
    stmt = select(StudentPsychAlert).order_by(StudentPsychAlert.id.desc())
    if status:
        stmt = stmt.where(StudentPsychAlert.status == status)
    if risk_level:
        stmt = stmt.where(StudentPsychAlert.risk_level == risk_level)
    if student_id:
        stmt = stmt.where(StudentPsychAlert.student_id == student_id)
    rows = db.scalars(stmt).all()
    allowed = {s.id for s in accessible_students(db, user)}
    return [alert_to_dict(db, a) for a in rows if a.student_id in allowed]


def follow_psych_alert(
    db: Session,
    user: AuthUser,
    alert_id: int,
    *,
    follow_record: str,
    status: str,
    is_false_positive: bool = False,
) -> dict[str, Any]:
    alert = db.get(StudentPsychAlert, alert_id)
    if alert is None:
        raise ApiError("预警不存在", code=4001, http_status=404)
    student = db.get(StudentInfo, alert.student_id)
    if student is None or not can_access_student(db, user, student):
        raise ApiError("无权跟进该学生预警", code=4001, http_status=403)
    if status not in ("following", "resolved", "dismissed"):
        raise ApiError("status 只能为 following/resolved/dismissed", code=4001, http_status=400)
    if is_false_positive:
        status = "dismissed"
    audit_write_or_raise(
        user.id,
        "student_psych_alert",
        "StudentPsychAlert",
        {"alert_id": alert_id, "status": status, "follow_record": follow_record, "is_false_positive": is_false_positive},
    )
    alert.status = status
    alert.follow_record = follow_record
    alert.is_false_positive = 1 if is_false_positive else 0
    alert.teacher_id = alert.teacher_id or user.id
    if status in ("resolved", "dismissed"):
        alert.resolved_time = now()
        # 若该学生已无其他待跟进高危预警，则把画像风险等级回落
        remaining = db.scalar(
            select(func.count()).select_from(StudentPsychAlert).where(
                StudentPsychAlert.student_id == alert.student_id,
                StudentPsychAlert.status.in_(("pending", "following")),
            )
        ) or 0
        business_remaining = db.scalar(
            select(func.count()).select_from(StudentHighRiskAlert).where(
                StudentHighRiskAlert.student_id == alert.student_id,
                StudentHighRiskAlert.status.in_(("pending", "following")),
            )
        ) or 0
        if remaining == 0 and business_remaining == 0 and not is_false_positive:
            profile = db.scalar(
                select(StudentPsychProfile).where(StudentPsychProfile.student_id == alert.student_id)
            )
            if profile is not None:
                profile.risk_level = "low"
                db.add(profile)
    db.add(alert)
    db.commit()
    db.refresh(alert)
    return alert_to_dict(db, alert)


def psych_statistics(db: Session, user: AuthUser) -> dict[str, Any]:
    alerts = list_psych_alerts(db, user)
    by_status: dict[str, int] = {}
    by_risk: dict[str, int] = {}
    for a in alerts:
        by_status[a["status"]] = by_status.get(a["status"], 0) + 1
        by_risk[a["risk_level"]] = by_risk.get(a["risk_level"], 0) + 1
    total = len(alerts)
    resolved = by_status.get("resolved", 0) + by_status.get("dismissed", 0)
    return {
        "total": total,
        "by_status": by_status,
        "by_risk": by_risk,
        "false_positive": by_status.get("dismissed", 0),
        "follow_rate": round(resolved / total * 100, 1) if total else 0.0,
        "pending": by_status.get("pending", 0),
    }


def student_psych_overview(db: Session, student_id: int) -> dict[str, Any]:
    """学生本人可见的心理概览（不含预警触发原因与跟进记录）。"""
    profile = db.scalar(select(StudentPsychProfile).where(StudentPsychProfile.student_id == student_id))
    records = db.scalars(
        select(StudentPsychRecord)
        .where(StudentPsychRecord.student_id == student_id)
        .order_by(StudentPsychRecord.id.desc())
        .limit(20)
    ).all()
    pending = db.scalar(
        select(func.count()).select_from(StudentPsychAlert).where(
            StudentPsychAlert.student_id == student_id,
            StudentPsychAlert.status.in_(("pending", "following")),
        )
    ) or 0
    risk = profile.risk_level if profile else "low"
    return {
        "profile": {
            "last_interaction_time": profile.last_interaction_time.isoformat(sep=" ")
            if profile and profile.last_interaction_time
            else None,
        },
        "recent_records": [
            {
                "id": r.id,
                "self_report": r.interaction_content,
                "record_date": r.record_date.isoformat() if r.record_date else None,
                "create_time": r.create_time.isoformat(sep=" ") if r.create_time else None,
            }
            for r in records
        ],
        "has_pending_support": bool(pending),
        "suggestions": build_suggestions(profile.latest_emotion_tag if profile else "平稳", risk),
        "resources": PSYCH_RESOURCES,
        "notice": AI_NOTICE,
    }


def student_overviews(db: Session, user: AuthUser) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for s in accessible_students(db, user):
        user_row = db.get(SysUser, s.user_id)
        profile = db.scalar(select(StudentPsychProfile).where(StudentPsychProfile.student_id == s.id))
        pending = db.scalar(
            select(func.count()).select_from(StudentPsychAlert).where(
                StudentPsychAlert.student_id == s.id,
                StudentPsychAlert.status.in_(("pending", "following")),
            )
        ) or 0
        result.append(
            {
                "student_id": s.id,
                "name": user_row.real_name if user_row else "",
                "school": s.school,
                "major": s.major,
                "abroad_country": s.abroad_country,
                "latest_emotion_tag": profile.latest_emotion_tag if profile else None,
                "emotion_score": profile.emotion_score if profile else None,
                "emotion_degree": profile.emotion_degree if profile else None,
                "risk_level": profile.risk_level if profile else "low",
                "pending_alerts": pending,
                "last_interaction_time": profile.last_interaction_time.isoformat(sep=" ")
                if profile and profile.last_interaction_time
                else None,
            }
        )
    # 高风险优先排序
    result.sort(key=lambda x: (-RISK_ORDER.get(x["risk_level"], 0), -x["pending_alerts"], x["student_id"]))
    return result


# ============================================================
# 新需求：情绪关键词追问（先查最近成绩）、情绪记录后台、7 天沉默召回
# ============================================================
def recent_score_check(db: Session, student: StudentInfo) -> dict[str, Any]:
    from services.academic_service import score_rows
    scored = sorted((r for r in score_rows(db, student.id) if r["score"] is not None),
                    key=lambda r: (r["create_time"] or "", r["id"]), reverse=True)
    latest = scored[0] if scored else None
    previous = scored[1] if len(scored) > 1 else None
    latest_score = float(latest["score"]) if latest else None
    previous_score = float(previous["score"]) if previous else None
    return {
        "has_scores": bool(scored),
        "count": len(scored),
        "latest": {
            "course_name": latest["course_name"],
            "score": latest_score,
            "semester": latest["semester"],
        }
        if latest
        else None,
        "previous": {
            "course_name": previous["course_name"],
            "score": previous_score,
            "semester": previous["semester"],
        }
        if previous
        else None,
        "declined": bool(latest_score is not None and previous_score is not None and latest_score < previous_score),
        "below_pass": bool(latest_score is not None and latest_score < 60),
    }


def build_mood_followup(db: Session, student: StudentInfo, analysis: dict[str, Any]) -> str | None:
    """负面情绪出现时，先检查关怀偏好及成绩使用许可（每次对话/每天最多一次）。"""
    tag = analysis.get("emotion_tag")
    risk = analysis.get("risk_level")
    if tag in ("积极", "平稳") or risk not in ("medium", "high"):
        return None
    if analysis.get("is_crisis") or tag == "危机":
        return None
    profile = get_or_create_profile(db, student.id)
    if profile.last_mood_check_date == today():
        return None
    from services import care_preferences as prefs
    if not prefs.allowed(db, student.id, now(), profile.last_mood_check_date):
        return None
    preference = prefs.read(db,student.id)
    question = "愿意聊聊最近发生了什么吗？也可以跳过这个问题。"
    if preference["use_scores"] and recent_score_check(db, student)["has_scores"]:
        question = "如果你愿意，我们可以一起梳理最近的学习记录，也可以聊别的事或跳过。"
    profile.last_mood_check_date = today()
    db.add(profile)
    db.flush()
    return question


def notify_emotion_care(db: Session, student: StudentInfo, followup: str) -> dict[str, Any]:
    """把情绪追问推送到学生站内消息。"""
    return notify_send(
        db,
        user_id=student.user_id,
        notification_type="emotion_care",
        title="想关心一下你现在的状态",
        content=followup,
        target_url="/qimei/?view=chat",
        channels=["system"],
        related_type="student_psych_record",
        related_id=student.id,
    )


def emotion_record_to_dict(db: Session, r: StudentPsychRecord, *, with_content: bool = True) -> dict[str, Any]:
    student = db.get(StudentInfo, r.student_id)
    user = db.get(SysUser, student.user_id) if student else None
    return {
        "id": r.id,
        "student_id": r.student_id,
        "student_name": user.real_name if user else "",
        "emotion_tag": r.emotion_tag,
        "emotion_score": r.emotion_score,
        "emotion_degree": r.emotion_degree,
        "source": r.source or "chat",
        "session_id": r.session_id,
        "message_id": r.message_id,
        "interaction_content": r.interaction_content if with_content else None,
        "keywords": r.trigger_keywords or [],
        "record_date": r.record_date.isoformat() if r.record_date else None,
        "create_time": r.create_time.isoformat(sep=" ") if r.create_time else None,
    }


def list_emotion_records(
    db: Session,
    user: AuthUser,
    *,
    student_id: int | None = None,
    emotion_tag: str | None = None,
    emotion_degree: str | None = None,
    keyword: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """后台管理中心：情绪对话记录（时间/心情状态/程度/关键词/原话）。"""
    allowed = {s.id for s in accessible_students(db, user)}
    stmt = select(StudentPsychRecord).order_by(StudentPsychRecord.id.desc())
    if student_id is not None:
        stmt = stmt.where(StudentPsychRecord.student_id == student_id)
    if emotion_tag:
        stmt = stmt.where(StudentPsychRecord.emotion_tag == emotion_tag)
    if emotion_degree:
        stmt = stmt.where(StudentPsychRecord.emotion_degree == emotion_degree)
    rows = db.scalars(stmt.limit(500)).all()
    items: list[dict[str, Any]] = []
    for r in rows:
        if r.student_id not in allowed:
            continue
        if keyword and keyword not in (r.interaction_content or "") and keyword not in ",".join(r.trigger_keywords or []):
            continue
        items.append(emotion_record_to_dict(db, r))
        if len(items) >= limit:
            break
    return {"items": items, "total": len(items)}


def emotion_statistics(db: Session, user: AuthUser) -> dict[str, Any]:
    allowed = {s.id for s in accessible_students(db, user)}
    rows = db.scalars(select(StudentPsychRecord).order_by(StudentPsychRecord.id.desc()).limit(2000)).all()
    rows = [r for r in rows if r.student_id in allowed]
    by_tag: dict[str, int] = {}
    by_degree: dict[str, int] = {}
    today_count = 0
    for r in rows:
        by_tag[r.emotion_tag or "未知"] = by_tag.get(r.emotion_tag or "未知", 0) + 1
        degree = r.emotion_degree or "轻度"
        by_degree[degree] = by_degree.get(degree, 0) + 1
        if r.record_date == today():
            today_count += 1
    return {
        "total": len(rows),
        "today": today_count,
        "by_tag": by_tag,
        "by_degree": by_degree,
        "high_degree": by_degree.get("重度", 0),
    }


def _pick_content(db: Session, content_type: str, country: str | None = None) -> WellbeingContent | None:
    rows = db.scalars(
        select(WellbeingContent).where(
            WellbeingContent.content_type == content_type,
            WellbeingContent.status == 1,
        ).order_by(WellbeingContent.id.desc()).limit(20)
    ).all()
    if not rows:
        return None
    if country:
        for r in rows:
            if r.country == country:
                return r
    for r in rows:
        if not r.country:
            return r
    return rows[0]


def build_care_push(db: Session, country: str | None, *, greeting_text: str, include_video: bool = True) -> str:
    """关怀不夹带促销。"""
    return greeting_text


def run_silence_recall_scan(db: Session, *, days: int | None = None, current: datetime | None = None) -> dict[str, Any]:
    from services import recall_service

    return recall_service.scan(db, max(1, days or settings.silence_recall_days), current or now())


# ============================================================
# 情绪判断知识库（原 emotion_kb.py 合并进来，减少文件拆分）
# 参考公开资料整理（不引入模型权重）：
# - DUTIR 情感词汇本体库（大连理工大学信息检索研究室）：7 大类 21 小类、强度 1/3/5/7/9
# - PHQ-9 抑郁筛查量表（Kroenke, Spitzer, Williams, 2001）：9 条目，0-4 分
# - GAD-7 广泛性焦虑量表（Spitzer 等, 2006）：7 条目，0-3 分
# - Chinese-MentalBERT（中文心理领域预训练模型，ACL Findings 2024）
# 说明：只落地可解释的词典+程度分级规则，情绪标签/程度可在后台维护；
# ============================================================
EMOTION_KB_SEED: list[dict[str, Any]] = [
    {
        "code": "crisis", "emotion_tag": "危机", "category": "危机干预", "degree": "重度", "severity": 5, "is_crisis": 1,
        "keywords": [
            "自杀", "轻生", "不想活", "活着没意思", "活着好累", "想死", "去死", "死了算了",
            "结束生命", "结束自己", "自残", "割腕", "跳楼", "安眠药", "离开这个世界",
            "活不下去", "撑不下去", "不想继续活", "不想活了", "活着没意义", "死了更好",
            "一了百了", "伤害自己", "了结自己", "服毒", "跳下去",
        ],
        "description": "出现自杀/自伤想法或计划，属于最高级别危机信号（DUTIR 强度 9 / PHQ-9 第 9 条阳性）。",
        "suggested_response": "立即启动人工转接（负责老师优先，无老师转顾问），回复以生命安全为先，提供 12356/010-82951332 与 110/120 信息。",
        "source": "DUTIR 情感词汇本体库; PHQ-9 第9条; Chinese-MentalBERT",
        "source_url": "http://ir.dlut.edu.cn/EmotionOntologyDownload",
    },
    {
        "code": "severe_depress", "emotion_tag": "低落", "category": "抑郁情绪", "degree": "重度", "severity": 4, "is_crisis": 0,
        "keywords": [
            "绝望", "崩溃", "撑不住", "没希望", "活着好累", "抑郁", "生无可恋", "毫无意义",
            "彻底失败", "一无是处", "想消失", "没人在乎", "永远好不了",
        ],
        "description": "重度抑郁情绪表达，接近 PHQ-9 中重度区间，需人工关注与专业评估。",
        "suggested_response": "表达共情与陪伴，说明已通知负责老师/顾问；建议尽快联系学校心理中心或拨打 12356。",
        "source": "PHQ-9 中重度区间; DUTIR; Chinese-MentalBERT", "source_url": "https://www.phqscreeners.com/",
    },
    {
        "code": "moderate_depress", "emotion_tag": "低落", "category": "抑郁情绪", "degree": "中度", "severity": 2, "is_crisis": 0,
        "keywords": [
            "低落", "难过", "伤心", "孤独", "想哭", "哭了", "提不起劲", "没意思", "没动力",
            "迷茫", "失败", "丢脸", "自卑", "心情不好", "不开心", "郁闷", "难受", "心情差",
            "好烦", "烦躁", "沮丧", "委屈", "失落",
        ],
        "description": "中度情绪低落，可能由学业/人际/申请压力引发，需要温和追问与安抚。",
        "suggested_response": "先共情，再结合最近成绩/申请情况询问具体原因，给出可执行的调节建议。",
        "source": "PHQ-9 轻度-中度区间; DUTIR; Chinese-MentalBERT", "source_url": "https://www.phqscreeners.com/",
    },
    {
        "code": "mild_depress", "emotion_tag": "低落", "category": "抑郁情绪", "degree": "轻度", "severity": 1, "is_crisis": 0,
        "keywords": ["有点难过", "不太开心", "没精神", "小失落", "不太好"],
        "description": "轻度情绪低落。", "suggested_response": "轻松回应，鼓励表达，必要时引导预约心理老师。",
        "source": "PHQ-9 轻度区间; DUTIR", "source_url": "https://www.phqscreeners.com/",
    },
    {
        "code": "severe_anxiety", "emotion_tag": "焦虑", "category": "焦虑情绪", "degree": "中度", "severity": 3, "is_crisis": 0,
        "keywords": [
            "焦虑", "恐慌", "心悸", "喘不过气", "惊恐", "失眠", "睡不着", "心慌",
            "紧张得睡不着", "压力好大", "要崩溃了", "考不好的话", "活得太累",
        ],
        "description": "明显焦虑或躯体化表现（GAD-7 中度以上 / PHQ-9 睡眠条目阳性）。",
        "suggested_response": "先稳定情绪（呼吸法），再给出可执行建议；持续两周以上建议专业咨询。",
        "source": "GAD-7; PHQ-9; DUTIR", "source_url": "https://www.phqscreeners.com/",
    },
    {
        "code": "mild_anxiety", "emotion_tag": "焦虑", "category": "焦虑情绪", "degree": "轻度", "severity": 1, "is_crisis": 0,
        "keywords": ["紧张", "担心", "压力", "慌", "害怕", "发愁", "忐忑"],
        "description": "轻度焦虑/压力表达。", "suggested_response": "确认担心来源（成绩/考试/申请），给出分步行动建议。",
        "source": "GAD-7 轻度; DUTIR", "source_url": "https://www.phqscreeners.com/",
    },
    {
        "code": "lonely", "emotion_tag": "孤独", "category": "孤独感", "degree": "中度", "severity": 2, "is_crisis": 0,
        "keywords": ["孤独", "没人理", "没人陪", "想家", "一个人", "孤单", "被孤立", "没朋友"],
        "description": "孤独/想家/人际疏离感。", "suggested_response": "共情并鼓励联系老师/同学/家人，提供当地互助资源。",
        "source": "DUTIR 情感词汇本体库; Chinese-MentalBERT", "source_url": "http://ir.dlut.edu.cn/EmotionOntologyDownload",
    },
    {
        "code": "fear", "emotion_tag": "恐惧", "category": "恐惧情绪", "degree": "中度", "severity": 2, "is_crisis": 0,
        "keywords": ["恐惧", "好怕", "吓人", "害怕", "不敢", "胆怯"],
        "description": "恐惧/不安情绪。", "suggested_response": "安抚情绪，帮助其把担心拆解为可处理的小问题。",
        "source": "DUTIR; Chinese-MentalBERT", "source_url": "http://ir.dlut.edu.cn/EmotionOntologyDownload",
    },
    {
        "code": "anger", "emotion_tag": "愤怒", "category": "愤怒情绪", "degree": "轻度", "severity": 1, "is_crisis": 0,
        "keywords": ["生气", "愤怒", "气死", "心烦", "恼火", "烦死了", "讨厌"],
        "description": "愤怒/烦躁情绪。", "suggested_response": "接纳情绪，帮助其表达诉求，避免对抗。",
        "source": "DUTIR; Chinese-MentalBERT", "source_url": "http://ir.dlut.edu.cn/EmotionOntologyDownload",
    },
    {
        "code": "fatigue", "emotion_tag": "疲惫", "category": "精力状态", "degree": "轻度", "severity": 1, "is_crisis": 0,
        "keywords": ["累", "疲惫", "好困", "熬夜", "熬不住", "精力不足", "没睡好"],
        "description": "疲惫/精力不足。", "suggested_response": "提醒规律作息与适度休息，关注是否伴随焦虑/抑郁。",
        "source": "DUTIR; PHQ-9 第4条（疲乏）", "source_url": "https://www.phqscreeners.com/",
    },
    {
        "code": "positive", "emotion_tag": "积极", "category": "积极情绪", "degree": "轻度", "severity": 0, "is_crisis": 0,
        "keywords": [
            "开心", "高兴", "谢谢", "不错", "挺好", "顺利", "放松", "满意", "期待", "加油",
            "有进步", "解决了", "太棒了", "喜欢",
        ],
        "description": "积极情绪表达。", "suggested_response": "肯定与鼓励，保持正向互动。",
        "source": "DUTIR 积极情绪; Chinese-MentalBERT", "source_url": "http://ir.dlut.edu.cn/EmotionOntologyDownload",
    },
    {
        "code": "calm", "emotion_tag": "平稳", "category": "中性", "degree": "轻度", "severity": 0, "is_crisis": 0,
        "keywords": [], "description": "未识别到明显情绪关键词时的默认状态。",
        "suggested_response": "自然回应，保持倾听。", "source": "默认规则", "source_url": "",
    },
]

_TIE_ORDER = [
    "crisis", "severe_depress", "moderate_depress", "mild_depress", "severe_anxiety",
    "mild_anxiety", "lonely", "fear", "anger", "fatigue", "positive", "calm",
]

_BUILTIN_EXTRA_KEYWORDS: dict[str, list[str]] = {
    "mild_depress": ["不太理想", "不理想", "没考好", "考砸", "没考好试", "没发挥好", "成绩不理想"],
    "moderate_depress": ["成绩下降", "成绩下滑", "成绩退步", "挂科了", "很失落", "好沮丧", "心累"],
}


def _emotion_kb_entries(db: Session | None) -> list[dict[str, Any]]:
    """优先读取后台维护的 emotion_knowledge，没有则使用内置种子。"""
    if db is not None:
        try:
            rows = db.scalars(
                select(EmotionKnowledge).where(EmotionKnowledge.status == 1).order_by(EmotionKnowledge.id)
            ).all()
            if rows:
                return [
                    {
                        "code": r.code, "emotion_tag": r.emotion_tag, "category": r.category,
                        "degree": r.degree, "severity": r.severity, "is_crisis": r.is_crisis,
                        "keywords": r.keywords or [], "description": r.description,
                        "suggested_response": r.suggested_response, "source": r.source, "source_url": r.source_url,
                    }
                    for r in rows
                ]
        except Exception:  # noqa: BLE001 — 表不存在时降级到内置知识库
            pass
    return [dict(e) for e in EMOTION_KB_SEED]


def _degree_from_severity(severity: int) -> str:
    if severity >= 4:
        return "重度"
    if severity >= 2:
        return "中度"
    return "轻度"


def _emotion_kb_analyze(content: str, db: Session | None = None) -> dict[str, Any]:
    """基于知识库做关键词情绪判断，返回标签/程度/评分/命中关键词/建议。"""
    text = (content or "").strip()
    entries = _emotion_kb_entries(db)
    hits: list[tuple[dict[str, Any], list[str]]] = []
    all_keywords: list[str] = []
    for entry in entries:
        kws = list(entry.get("keywords") or [])
        for extra in _BUILTIN_EXTRA_KEYWORDS.get(entry.get("code"), []):
            if extra not in kws:
                kws.append(extra)
        matched = [k for k in kws if k and k in text]
        if matched:
            hits.append((entry, matched))
            all_keywords.extend(matched)
    if not hits:
        base = next((e for e in entries if e["code"] == "calm"), None)
        hits = [(base or EMOTION_KB_SEED[-1], [])]

    def rank(item: tuple[dict[str, Any], list[str]]):
        e = item[0]
        code = e["code"]
        order = _TIE_ORDER.index(code) if code in _TIE_ORDER else 99
        return (-int(e.get("severity") or 0), order)

    hits.sort(key=rank)
    primary = hits[0][0]
    matched_count = sum(len(m) for _, m in hits)
    severity = int(primary.get("severity") or 0)
    is_crisis = any(int(e.get("is_crisis") or 0) == 1 for e, _ in hits)

    if is_crisis:
        risk = "high"
    elif severity >= 4:
        risk = "high"
    elif severity >= 2:
        risk = "medium"
    else:
        risk = "low"

    tag = "危机" if is_crisis else primary["emotion_tag"]
    degree = "重度" if is_crisis else _degree_from_severity(severity)
    if severity >= 5:
        score = 5
    elif severity >= 4:
        score = 20
    elif severity >= 3:
        score = 38
    elif severity >= 2:
        score = 55
    elif severity >= 1:
        score = 70
    else:
        score = 88 if tag == "积极" else 82
    if not is_crisis and severity < 4 and matched_count > 1:
        score = max(0, score - 4 * min(matched_count - 1, 3))
    if tag == "积极" and severity == 0:
        score = min(100, score + 4)

    keywords = list(dict.fromkeys(all_keywords))
    return {
        "emotion_tag": tag,
        "emotion_score": score,
        "emotion_degree": degree,
        "severity": severity,
        "risk_level": risk,
        "is_crisis": is_crisis,
        "keywords": keywords,
        "matched": [e["code"] for e, _ in hits],
        "suggested_response": primary.get("suggested_response"),
        "suggestions": build_suggestions(tag, risk),
        "resources": PSYCH_RESOURCES,
        "notice": AI_NOTICE,
    }


def seed_emotion_knowledge(db: Session) -> int:
    """把内置知识库写入表（已存在的 code 不覆盖，便于后台人工调整）。"""
    created = 0
    for item in EMOTION_KB_SEED:
        exists = db.scalar(select(EmotionKnowledge).where(EmotionKnowledge.code == item["code"]))
        if exists is not None:
            continue
        row = EmotionKnowledge(
            code=item["code"], emotion_tag=item["emotion_tag"], category=item.get("category"),
            degree=item["degree"], severity=item["severity"], keywords=item["keywords"],
            description=item.get("description"), suggested_response=item.get("suggested_response"),
            source=item.get("source"), source_url=item.get("source_url"),
            is_crisis=item.get("is_crisis", 0), status=1,
        )
        db.add(row)
        created += 1
    if created:
        db.commit()
    return created


# ============================================================
# 人工转接（原 handover_service.py 合并进来）：负责老师优先，无老师时转顾问
# ============================================================
SOURCE_LABELS = {
    "psych_crisis": "心理危机",
    "business_risk": "业务高危（退费/退学/家庭变故）",
    "life_interest": "生活/升学政策兴趣",
    "exam_apply": "考试/考务申请",
    "custom_reminder": "自定义提醒",
    "manual": "学生主动转人工",
}

TARGET_VIEW = {
    "psych_crisis": "risk",
    "business_risk": "risk",
    "life_interest": "life",
    "exam_apply": "academic",
    "manual": "risk",
}


def _staff_recipient(db: Session, user: SysUser | None) -> bool:
    if not user or user.user_type not in ("employee", "admin") or user.status not in ("normal", "active"):
        return False
    role = db.get(SysRole, user.role_id) if user.role_id else None
    return not role or role.role_code not in ("student", "parent", "guardian", "guardian_parent")


def resolve_handover_target(db: Session, student: StudentInfo) -> tuple[SysUser | None, str | None]:
    """返回 (接收人, 角色)：负责老师 → 负责顾问（申请进度 handler_id）→ 管理员/经理兜底。"""
    if student.class_teacher_id:
        teacher = db.get(SysUser, student.class_teacher_id)
        if _staff_recipient(db, teacher):
            return teacher, "teacher"

    handler_id = db.scalar(
        select(ApplicationProgress.handler_id)
        .where(
            ApplicationProgress.student_id == student.id,
            ApplicationProgress.handler_id.is_not(None),
        )
        .order_by(ApplicationProgress.update_time.desc(), ApplicationProgress.id.desc())
        .limit(1)
    )
    if handler_id:
        consultant = db.get(SysUser, handler_id)
        if _staff_recipient(db, consultant):
            return consultant, "consultant"

    rows = [row for row in db.scalars(select(SysUser).where(
        SysUser.user_type.in_(("employee", "admin")), SysUser.status.in_(("normal", "active"))
    ).order_by(SysUser.id)) if _staff_recipient(db, row)]
    for row in rows:
        if row.user_type == "admin":
            return row, "manager"
    for row in rows:
        role = db.get(SysRole, row.role_id) if row.role_id else None
        if role is not None and role.role_code in ("manager", "director", "ceo"):
            return row, "manager"
    return None, None


def find_consultant(db: Session, student: StudentInfo) -> SysUser | None:
    """仅查找负责顾问（申请进度 handler_id），不兜底到管理员。"""
    handler_id = db.scalar(
        select(ApplicationProgress.handler_id)
        .where(
            ApplicationProgress.student_id == student.id,
            ApplicationProgress.handler_id.is_not(None),
        )
        .order_by(ApplicationProgress.update_time.desc(), ApplicationProgress.id.desc())
        .limit(1)
    )
    if not handler_id:
        return None
    user = db.get(SysUser, handler_id)
    if user is None or (user.status or "normal") != "normal":
        return None
    return user


def _handover_student_name(db: Session, student: StudentInfo) -> str:
    user = db.get(SysUser, student.user_id)
    return user.real_name if user else f"学生{student.id}"


def open_handover(
    db: Session,
    student: StudentInfo,
    *,
    source_type: str,
    reason: str,
    detail: str | None = None,
    operator_id: int | str = "system",
    notify_user: SysUser | None = None,
    notify_role: str | None = None,
) -> dict[str, Any]:
    """创建人工转接并通知接收人。返回 {handover_id, target_id, target_name, target_role, notified}。"""
    if notify_user is not None and _staff_recipient(db, notify_user):
        target, role = notify_user, notify_role or "teacher"
    else:
        target, role = resolve_handover_target(db, student)

    fields = {"source_type": source_type, "handover_user_id": target.id if target else None,
              "handover_role": role}
    evidence = (_crisis_insert_evidence(student, operator_id, "student_human_handover", **fields)
                if source_type == "psych_crisis" else {"student_id": student.id, **fields})
    audit_write_or_raise(operator_id, "student_human_handover", "StudentHumanHandover", evidence)
    row = StudentHumanHandover(
        student_id=student.id,
        source_type=source_type,
        reason=reason[:2000],
        detail=(detail or "")[:4000] or None,
        handover_user_id=target.id if target else None,
        handover_role=role,
        status="pending",
    )
    db.add(row)
    db.flush()

    notified = False
    notification: dict[str, Any] | None = None
    if target is not None:
        notification = _dispatch_support(db, row)
        notified = notification.get("send_status") == "sent" and not notification.get("is_mock")
    else:
        logger.warning("学生 %s 无可通知的老师/顾问/管理员，转接已记录但未通知", student.id)

    db.flush()
    return {
        "handover_id": row.id,
        "status": row.status,
        "dispatch_status": ("simulation" if (notification or {}).get("is_mock") else
                            (notification or {}).get("send_status", "unassigned")),
        "target_id": target.id if target else None,
        "target_name": target.real_name if target else None,
        "target_role": role,
        "notified": notified,
        "notification": notification,
    }


def handover_to_dict(db: Session, row: StudentHumanHandover) -> dict[str, Any]:
    student = db.get(StudentInfo, row.student_id)
    s_user = db.get(SysUser, student.user_id) if student else None
    target = db.get(SysUser, row.handover_user_id) if row.handover_user_id else None
    return {
        "id": row.id,
        "student_id": row.student_id,
        "student_name": s_user.real_name if s_user else "",
        "source_type": row.source_type,
        "source_label": SOURCE_LABELS.get(row.source_type, row.source_type),
        "business_alert_id": refund_service.alert_id(row),
        "reason": row.reason,
        "detail": row.detail,
        "handover_user_id": row.handover_user_id,
        "handover_user_name": target.real_name if target else None,
        "handover_role": row.handover_role,
        "handover_role_label": {
            "teacher": "负责老师", "consultant": "负责顾问", "manager": "管理员/经理", "unassigned": "未分配",
        }.get(row.handover_role or "", row.handover_role),
        "status": row.status,
        "accepted_at": row.accepted_at.isoformat(sep=" ") if row.accepted_at else None,
        "closed_at": row.closed_at.isoformat(sep=" ") if row.closed_at else None,
        "create_time": row.create_time.isoformat(sep=" ") if row.create_time else None,
    }


def my_handovers(db: Session, user: AuthUser) -> list[dict]:
    """只向本人展示主动发起的转人工进度，不返回原话、内部告警、接收人或通知正文。"""
    if not user.is_student:
        raise ApiError("仅学生本人可查看转人工进度", http_status=403)
    student = require_own_student(db, user)
    request, notice = StudentHumanHandover, StudentNotifyOutbox
    rows = db.execute(select(
        request.id, request.status, request.handover_user_id, request.create_time,
        request.accepted_at, request.closed_at
    ).where(request.student_id == student.id, request.source_type == "manual")
        .order_by(request.id.desc()).limit(50)).all()
    if not rows:
        return []
    receipts = {}
    for receipt in db.execute(select(
        notice.related_id, notice.user_id, notice.status, notice.is_mock
    ).where(notice.related_type == "student_human_handover",
            notice.notification_type == "human_handover",
            notice.related_id.in_([r.id for r in rows])).order_by(notice.id.desc())):
        receipts.setdefault((receipt.related_id, receipt.user_id), receipt)

    result = []
    for row in rows:
        receipt = receipts.get((row.id, row.handover_user_id))
        dispatch = "unassigned" if row.handover_user_id is None else "unknown"
        if receipt and receipt.status in ("sent", "failed", "accepted", "not_accepted"):
            dispatch = receipt.status
        result.append({
            "handover_id": row.id, "status": row.status, "dispatch_status": dispatch,
            "is_mock": bool(receipt.is_mock) if receipt else None,
            "created_at": row.create_time.isoformat() if row.create_time else None,
            "accepted_at": row.accepted_at.isoformat() if row.accepted_at else None,
            "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        })
    return result


def list_handovers(db: Session, user: AuthUser, *, status: str | None = None, source_type: str | None = None) -> list[dict[str, Any]]:
    stmt = select(StudentHumanHandover).order_by(StudentHumanHandover.id.desc())
    if not user.is_staff:
        raise ApiError("无权查看转接", http_status=403)
    if not user.is_manager:
        stmt = stmt.where(StudentHumanHandover.handover_user_id == user.id)
    if status:
        stmt = stmt.where(StudentHumanHandover.status == status)
    if source_type:
        stmt = stmt.where(StudentHumanHandover.source_type == source_type)
    return [handover_to_dict(db, r) for r in db.scalars(stmt.limit(200)).all()]


def close_handover(db: Session, user: AuthUser, handover_id: int, *, status: str = "closed") -> dict[str, Any]:
    row = db.scalar(select(StudentHumanHandover).filter_by(id=handover_id)
                    .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise ApiError("转接记录不存在", code=4001, http_status=404)
    if not user.is_staff or row.handover_user_id != user.id:
        raise ApiError("仅当前接收人可处理", http_status=403)
    if status == row.status and status in ("accepted", "closed"):
        return handover_to_dict(db, row)
    if status == "closed" and refund_service.alert_id(row):
        raise ApiError("请在退费预警中填写处理结果并结案，转接单会同步关闭", http_status=409)
    if (row.status, status) not in (("pending", "accepted"), ("accepted", "closed")):
        raise ApiError("请先接单，已关闭的转接不能重新接单", http_status=409)
    audit_write_or_raise(user.id, "student_human_handover", "StudentHumanHandover",
                         {"handover_id": row.id, "status": status})
    row.status = status
    if status == "accepted":
        row.accepted_at = now()
    if status == "closed":
        row.closed_at = now()
    db.add(row)
    db.commit()
    db.refresh(row)
    return handover_to_dict(db, row)
