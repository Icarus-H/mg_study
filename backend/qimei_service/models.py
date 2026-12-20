"""SQLAlchemy 模型。

说明：
- `StudentInfo`、`AcademicDeadline`、`StudentPsychProfile/Record/Alert`、
  `ApplicationProgress`、`OverseasLifeKnowledge` 为齐镁 Owner 表（可写）。
- `SysUser`、`SysRole`、`StudentScore`、`CourseProject`、`IntentConfig` 等
  为只读表，仅 SELECT，不在本服务写库。
- 带“新增”注释的表是本次为满足会议新增需求（老带新、业务高危、聊天记录、
  通知出站记录、提醒设置等）在齐镁模块内新增的表，不修改 docs/db_init.sql。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from db import Base


def _id() -> Mapped[int]:
    return mapped_column(BigInteger, primary_key=True, autoincrement=True)


def _ct() -> Mapped[datetime]:
    return mapped_column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))


def _ut() -> Mapped[datetime]:
    return mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=datetime.now,
    )


# ============================================================
# 公共底座（只读）
# ============================================================
class SysUser(Base):
    __tablename__ = "sys_user"

    id: Mapped[int] = _id()
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    real_name: Mapped[str] = mapped_column(String(64), nullable=False)
    user_type: Mapped[str] = mapped_column(String(32), nullable=False)
    role_id: Mapped[int | None] = mapped_column(BigInteger)
    department: Mapped[str | None] = mapped_column(String(128))
    contact_info: Mapped[str | None] = mapped_column(String(128))
    wechat_openid: Mapped[str | None] = mapped_column(String(128))
    wecom_userid: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")


class SysRole(Base):
    __tablename__ = "sys_role"

    id: Mapped[int] = _id()
    role_code: Mapped[str] = mapped_column(String(32), nullable=False)
    role_name: Mapped[str] = mapped_column(String(64), nullable=False)


# ============================================================
# 齐镁 Owner 表（原有）
# ============================================================
class StudentInfo(Base):
    __tablename__ = "student_info"

    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    student_no: Mapped[str | None] = mapped_column(String(64))
    school: Mapped[str | None] = mapped_column(String(128))
    major: Mapped[str | None] = mapped_column(String(128))
    grade: Mapped[str | None] = mapped_column(String(32))
    abroad_country: Mapped[str | None] = mapped_column(String(64))
    class_teacher_id: Mapped[int | None] = mapped_column(BigInteger)
    enroll_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class AcademicDeadline(Base):
    __tablename__ = "academic_deadline"

    id: Mapped[int] = _id()
    student_id: Mapped[int | None] = mapped_column(BigInteger)
    deadline_type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    # 2026-12 需求：学业考务按“国家 + 考试名称”消歧查询（齐镁 Owner 表，自动迁移补列）
    country: Mapped[str | None] = mapped_column(String(64))
    exam_name: Mapped[str | None] = mapped_column(String(128))
    deadline: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    reminder_enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    reminder_days: Mapped[list | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentPsychProfile(Base):
    __tablename__ = "student_psych_profile"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    latest_emotion_tag: Mapped[str | None] = mapped_column(String(64))
    emotion_score: Mapped[int | None] = mapped_column(Integer)
    last_interaction_time: Mapped[datetime | None] = mapped_column(DateTime)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    weekly_summary: Mapped[dict | None] = mapped_column(JSON)
    emotion_degree: Mapped[str | None] = mapped_column(String(16))
    last_morning_greeting_date: Mapped[date | None] = mapped_column(Date)
    last_class_reminder_date: Mapped[date | None] = mapped_column(Date)
    last_silence_recall_time: Mapped[datetime | None] = mapped_column(DateTime)
    last_mood_check_date: Mapped[date | None] = mapped_column(Date)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentPsychRecord(Base):
    __tablename__ = "student_psych_record"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    emotion_tag: Mapped[str | None] = mapped_column(String(64))
    emotion_score: Mapped[int | None] = mapped_column(Integer)
    emotion_degree: Mapped[str | None] = mapped_column(String(16))
    source: Mapped[str | None] = mapped_column(String(32), default="chat")
    session_id: Mapped[int | None] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    interaction_content: Mapped[str | None] = mapped_column(Text)
    trigger_keywords: Mapped[list | None] = mapped_column(JSON)
    record_date: Mapped[date] = mapped_column(Date, nullable=False)
    create_time: Mapped[datetime] = _ct()


class StudentPsychAlert(Base):
    __tablename__ = "student_psych_alert"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    trigger_reason: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="high")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    teacher_id: Mapped[int | None] = mapped_column(BigInteger)
    follow_record: Mapped[str | None] = mapped_column(Text)
    resolved_time: Mapped[datetime | None] = mapped_column(DateTime)
    # 该列由本服务自动迁移补充（误报标记）
    is_false_positive: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    emotion_degree: Mapped[str | None] = mapped_column(String(16))
    handover_user_id: Mapped[int | None] = mapped_column(BigInteger)
    handover_role: Mapped[str | None] = mapped_column(String(32))
    handover_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()


class ApplicationProgress(Base):
    __tablename__ = "application_progress"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_school: Mapped[str | None] = mapped_column(String(128))
    target_major: Mapped[str | None] = mapped_column(String(128))
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    progress_detail: Mapped[str | None] = mapped_column(Text)
    deadline: Mapped[date | None] = mapped_column(Date)
    next_action: Mapped[str | None] = mapped_column(String(255))
    handler_id: Mapped[int | None] = mapped_column(BigInteger)
    # P0 阳光服务链：节点 SLA 天数（超时预警），startup 自动补列
    sla_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    # 五大痛点：申请管理中心（国家/学位/入学季/申请编号/网申留痕/确认邮件等），startup 自动补列
    country: Mapped[str | None] = mapped_column(String(64))
    degree: Mapped[str | None] = mapped_column(String(64))
    intake: Mapped[str | None] = mapped_column(String(64))
    application_no: Mapped[str | None] = mapped_column(String(128))
    portal_url: Mapped[str | None] = mapped_column(String(512))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    submitted_by: Mapped[int | None] = mapped_column(BigInteger)
    confirmation_email: Mapped[str | None] = mapped_column(String(255))
    app_status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    notes: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str | None] = mapped_column(String(16), default="normal")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class OverseasLifeKnowledge(Base):
    __tablename__ = "overseas_life_knowledge"

    id: Mapped[int] = _id()
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class OverseasSchoolKnowledge(Base):
    """海外院校知识库（学生助手按国家/学校关键字自动检索推送）。"""

    __tablename__ = "overseas_school_knowledge"

    id: Mapped[int] = _id()
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    city: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[str | None] = mapped_column(String(512))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


# ============================================================
# 只读的他人 Owner 表
# ============================================================
class StudentScore(Base):
    __tablename__ = "student_score"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    course_name: Mapped[str] = mapped_column(String(128), nullable=False)
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    semester: Mapped[str | None] = mapped_column(String(32))
    credit: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    recorded_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()


class StudentAdminService(Base):
    """教务服务记录（请假/考务查询）—— 他人模块表，只读。"""

    __tablename__ = "student_admin_service"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    service_type: Mapped[str] = mapped_column(String(32), nullable=False)
    leave_type: Mapped[str | None] = mapped_column(String(32))
    start_time: Mapped[datetime | None] = mapped_column(DateTime)
    end_time: Mapped[datetime | None] = mapped_column(DateTime)
    reason: Mapped[str | None] = mapped_column(Text)
    attachment_url: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    approver_id: Mapped[int | None] = mapped_column(BigInteger)
    approval_comment: Mapped[str | None] = mapped_column(String(512))
    approval_time: Mapped[datetime | None] = mapped_column(DateTime)
    related_academic_id: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()


class CourseProject(Base):
    __tablename__ = "course_project"

    id: Mapped[int] = _id()
    project_name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    target_audience: Mapped[str | None] = mapped_column(String(255))
    price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    duration: Mapped[str | None] = mapped_column(String(64))
    tags: Mapped[list | None] = mapped_column(JSON)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class IntentConfig(Base):
    __tablename__ = "intent_config"

    id: Mapped[int] = _id()
    intent_code: Mapped[str] = mapped_column(String(64), nullable=False)
    intent_name: Mapped[str] = mapped_column(String(128), nullable=False)
    scene: Mapped[str] = mapped_column(String(32), nullable=False)
    system_prompt: Mapped[str | None] = mapped_column(Text)
    routing_rule: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


# ============================================================
# 本次新增的齐镁模块表（不改公共 db_init.sql，启动时自动创建/迁移）
# ============================================================
class StudentChatSession(Base):
    __tablename__ = "student_chat_session"
    # 清空摘要后仍须保留整理边界，不能从聊天原文复原已遗忘内容。
    memory_after_id: Mapped[int | None] = mapped_column(BigInteger)
    preferred_language: Mapped[str | None] = mapped_column(String(16))

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(255))
    last_intent: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentChatMessage(Base):
    __tablename__ = "student_chat_message"
    memory_excluded: Mapped[int | None] = mapped_column(Integer)

    id: Mapped[int] = _id()
    session_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user/assistant/teacher/system
    content: Mapped[str] = mapped_column(Text, nullable=False)
    intent_code: Mapped[str | None] = mapped_column(String(64))
    create_time: Mapped[datetime] = _ct()


class StudentHighRiskAlert(Base):
    """业务高危预警：退费/退单、退学、家庭破产/变故等（心理类仍写 student_psych_alert）。"""

    __tablename__ = "student_high_risk_alert"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    risk_type: Mapped[str] = mapped_column(String(32), nullable=False)  # refund/dropout/family_bankruptcy/other
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="high")
    trigger_reason: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_message: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    is_false_positive: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    teacher_id: Mapped[int | None] = mapped_column(BigInteger)
    follow_record: Mapped[str | None] = mapped_column(Text)
    notified: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    resolved_time: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentUpsellConsent(Base):
    __tablename__ = "student_upsell_consent"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True)
    consent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    contact_preference: Mapped[str | None] = mapped_column(String(64))
    last_prompt_time: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentUpsellLead(Base):
    """增值线索本地台账：等待/调用 zenan 的线索 API 后回填 zenan_lead_id。"""

    __tablename__ = "student_upsell_lead"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    interest_type: Mapped[str] = mapped_column(String(64), nullable=False, default="升学")
    intended_country: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_consent")
    zenan_lead_id: Mapped[int | None] = mapped_column(BigInteger)
    push_response: Mapped[str | None] = mapped_column(Text)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentReferral(Base):
    """老带新推荐/优惠记录。"""

    __tablename__ = "student_referral"

    id: Mapped[int] = _id()
    referrer_student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    referral_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    referee_name: Mapped[str] = mapped_column(String(64), nullable=False)
    referee_contact: Mapped[str | None] = mapped_column(String(128))
    referee_student_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="invited")  # invited/registered/enrolled/cancelled
    reward_type: Mapped[str] = mapped_column(String(32), nullable=False, default="discount")
    referrer_discount_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    referee_discount_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    referrer_discount_code: Mapped[str | None] = mapped_column(String(32), unique=True)
    referee_discount_code: Mapped[str | None] = mapped_column(String(32), unique=True)
    reward_status: Mapped[str] = mapped_column(String(16), nullable=False, default="none")  # none/pending/issued/used/expired
    note: Mapped[str | None] = mapped_column(String(255))
    enrolled_at: Mapped[datetime | None] = mapped_column(DateTime)
    rewarded_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentDeadlineSetting(Base):
    __tablename__ = "student_deadline_setting"
    __table_args__ = (UniqueConstraint("student_id", "deadline_id", name="uk_student_deadline"),)

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    deadline_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    remind_days: Mapped[list | None] = mapped_column(JSON)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentDeadlineReminderLog(Base):
    __tablename__ = "student_deadline_reminder_log"
    __table_args__ = (
        UniqueConstraint(
            "deadline_id", "student_id", "remind_days_before", "sent_date",
            name="uk_deadline_reminder_daily",
        ),
    )

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    deadline_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    remind_days_before: Mapped[int] = mapped_column(Integer, nullable=False)
    sent_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="sent")
    create_time: Mapped[datetime] = _ct()


class StudentNotifyEvent(Base):
    """一个业务事件一行。每次实际提交的回包另存入出站记录。"""
    __tablename__ = "student_notify_event"
    __table_args__ = (Index("ix_notify_event_due", "status", "next_at"),)

    id: Mapped[int] = _id()
    event_key: Mapped[str] = mapped_column(String(160), unique=True)
    kind: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[int] = mapped_column(BigInteger)
    student_id: Mapped[int] = mapped_column(BigInteger)
    user_id: Mapped[int] = mapped_column(BigInteger)
    event_day: Mapped[date] = mapped_column(Date)
    days_before: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime | None] = mapped_column(DateTime)
    outbox_id: Mapped[int | None] = mapped_column(BigInteger)
    log_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    is_mock: Mapped[int] = mapped_column(Integer)
    receipts: Mapped[list] = mapped_column(JSON, default=list)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()
    __mapper_args__ = {"version_id_col": revision}


class StudentNotifyOutbox(Base):
    """本服务调用文浩通知中心的出站记录（Mock 阶段也留痕便于演示）。"""

    __tablename__ = "student_notify_outbox"

    id: Mapped[int] = _id()
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    notification_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    target_url: Mapped[str | None] = mapped_column(String(512))
    channels: Mapped[list | None] = mapped_column(JSON)
    related_type: Mapped[str | None] = mapped_column(String(64))
    related_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="sent")
    is_mock: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    response: Mapped[str | None] = mapped_column(Text)
    is_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()


class EmotionKnowledge(Base):
    """情绪判断知识库（DUTIR/PHQ-9/GAD-7/Chinese-MentalBERT 等公开来源整理）。"""

    __tablename__ = "emotion_knowledge"

    id: Mapped[int] = _id()
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    emotion_tag: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str | None] = mapped_column(String(64))
    degree: Mapped[str] = mapped_column(String(16), nullable=False, default="轻度")  # 轻度/中度/重度
    severity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)  # 1-5
    keywords: Mapped[list | None] = mapped_column(JSON)
    description: Mapped[str | None] = mapped_column(Text)
    suggested_response: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(255))
    source_url: Mapped[str | None] = mapped_column(String(512))
    is_crisis: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class WellbeingContent(Base):
    """心理关怀主动推送内容库：问候/网络热梗/国家宣传视频/鼓励语。"""

    __tablename__ = "wellbeing_content"

    id: Mapped[int] = _id()
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)  # greeting/meme/video/encouragement
    country: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    media_url: Mapped[str | None] = mapped_column(String(512))
    tags: Mapped[list | None] = mapped_column(JSON)
    source: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentChatFlow(Base):
    """多轮对话状态机：学业考务查询/考试申请/自定义提醒/生活兴趣等槽位收集。"""

    __tablename__ = "student_chat_flow"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    session_id: Mapped[int | None] = mapped_column(BigInteger)
    flow_type: Mapped[str] = mapped_column(String(32), nullable=False)
    slots: Mapped[dict | None] = mapped_column(JSON)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="collecting")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentExamApplication(Base):
    """学生考试/考务报名申请。"""

    __tablename__ = "student_exam_application"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    exam_name: Mapped[str] = mapped_column(String(128), nullable=False)
    exam_type: Mapped[str | None] = mapped_column(String(64))
    exam_date: Mapped[date | None] = mapped_column(Date)
    exam_location: Mapped[str | None] = mapped_column(String(128))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="submitted")
    source: Mapped[str | None] = mapped_column(String(32), default="chat")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentCustomReminder(Base):
    """学生自定义提醒（如“明天早上提醒我交材料”）及考试倒计时提醒。"""

    __tablename__ = "student_custom_reminder"
    timezone: Mapped[str] = mapped_column(String(40), default="Asia/Shanghai")

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    remind_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    repeat_rule: Mapped[str] = mapped_column(String(16), nullable=False, default="once")  # once/daily
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="custom")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending/sent/cancelled
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    related_id: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class OverseasStudyPolicy(Base):
    """海外升学政策库（供生活支持关键词触发与个性化推荐）。"""

    __tablename__ = "overseas_study_policy"

    id: Mapped[int] = _id()
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    target_audience: Mapped[str | None] = mapped_column(String(255))
    discount_policy: Mapped[str | None] = mapped_column(Text)
    video_url: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class OverseasPromoVideo(Base):
    """各国家/地区宣传短视频库。"""

    __tablename__ = "overseas_promo_video"

    id: Mapped[int] = _id()
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    video_url: Mapped[str] = mapped_column(String(512), nullable=False)
    cover_url: Mapped[str | None] = mapped_column(String(512))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentLifeInterest(Base):
    """学生在生活支持/升学政策中表达的兴趣线索（含是否感兴趣与顾问跟进状态）。"""

    __tablename__ = "student_life_interest"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    country: Mapped[str | None] = mapped_column(String(64))
    keyword: Mapped[str | None] = mapped_column(String(128))
    matched_policy_id: Mapped[int | None] = mapped_column(BigInteger)
    interested: Mapped[int | None] = mapped_column(Integer)  # None=待确认, 1=感兴趣, 0=不感兴趣
    preferred_country: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="asked")  # asked/interested/not_interested/recommended/handover
    consultant_id: Mapped[int | None] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(Text)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentHumanHandover(Base):
    """人工转接记录：负责老师优先，无老师时转对应顾问。"""

    __tablename__ = "student_human_handover"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)  # psych_crisis/business_risk/life_interest/exam_apply
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    handover_user_id: Mapped[int | None] = mapped_column(BigInteger)
    handover_role: Mapped[str | None] = mapped_column(String(32))  # teacher/consultant
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending/accepted/closed
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentGuardianAuthorization(Base):
    """家长/监护人单独访问授权（默认无权限，逐人授权）。"""

    __tablename__ = "student_guardian_authorization"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    guardian_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    relation: Mapped[str | None] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="read")  # read
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")  # active/revoked
    authorized_by: Mapped[int | None] = mapped_column(BigInteger)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    # 可见范围（progress/documents/tasks/materials/applications/communications/fees/offers/predeparture）
    visible_scopes: Mapped[list | None] = mapped_column(JSON)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


# ============================================================
# P0 阳光服务链：进度时间轴证据 / SLA 超时 / 文书确认 / 顾问交接
# ============================================================
class StudentProgressEvent(Base):
    """申请进度时间轴事件（含证据附件：网申截图、邮件原文、回执、文书版本等）。"""

    __tablename__ = "student_progress_event"

    id: Mapped[int] = _id()
    progress_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, default="update")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    stage: Mapped[str | None] = mapped_column(String(32))
    evidence: Mapped[list | None] = mapped_column(JSON)  # [{name,url,note}]
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(64))
    create_time: Mapped[datetime] = _ct()


class StudentProgressSlaLog(Base):
    """SLA 超时预警发送去重日志（同一节点/级别/天只发一次）。"""

    __tablename__ = "student_progress_sla_log"
    __table_args__ = (
        UniqueConstraint("progress_id", "level", "sent_date", name="uk_progress_sla_daily"),
    )

    id: Mapped[int] = _id()
    progress_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False)  # warning/overdue
    reason: Mapped[str | None] = mapped_column(Text)
    sent_date: Mapped[date] = mapped_column(Date, nullable=False)
    create_time: Mapped[datetime] = _ct()


class StudentDocument(Base):
    """文书版本库：学生/监护人确认后生效，每次修改保留历史版本。"""

    __tablename__ = "student_document"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    content: Mapped[str | None] = mapped_column(Text)
    file_url: Mapped[str | None] = mapped_column(String(512))
    change_note: Mapped[str | None] = mapped_column(String(255))
    previous_id: Mapped[int | None] = mapped_column(BigInteger)
    is_current: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # pending_student/pending_guardian/confirmed/rejected
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending_student")
    student_confirmed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    student_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    student_comment: Mapped[str | None] = mapped_column(Text)
    guardian_confirmed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    guardian_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    guardian_comment: Mapped[str | None] = mapped_column(Text)
    rejected_by_role: Mapped[str | None] = mapped_column(String(16))
    reject_reason: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[int | None] = mapped_column(BigInteger)
    # 五大痛点：AI+顾问审核协作 / 结构化纲要 / 真实性确认 / 贡献者
    outline: Mapped[str | None] = mapped_column(Text)
    ai_generated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ai_model: Mapped[str | None] = mapped_column(String(128))
    strategy_id: Mapped[int | None] = mapped_column(BigInteger)
    contributors: Mapped[list | None] = mapped_column(JSON)
    authenticity_confirmed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    authenticity_confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    authenticity_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentDocumentConfirmation(Base):
    """文书确认/驳回留痕（学生与授权监护人分别确认）。"""

    __tablename__ = "student_document_confirmation"

    id: Mapped[int] = _id()
    document_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    confirmer_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    confirmer_role: Mapped[str] = mapped_column(String(16), nullable=False)  # student/guardian
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # confirmed/rejected
    comment: Mapped[str | None] = mapped_column(Text)
    create_time: Mapped[datetime] = _ct()


class StudentConsultantHandover(Base):
    """顾问数字交接包：规划思路/已做决策/待办/风险提示 + 自动快照。"""

    __tablename__ = "student_consultant_handover"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    from_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    to_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    plan_summary: Mapped[str | None] = mapped_column(Text)
    decisions: Mapped[str | None] = mapped_column(Text)
    todos: Mapped[list | None] = mapped_column(JSON)  # [{title,due_date,status}]
    risk_notes: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")  # pending/accepted/cancelled
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    accepted_by: Mapped[int | None] = mapped_column(BigInteger)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


# ============================================================
# 五大痛点扩展：透明申请管理中心 / 数字档案团队 / AI 文书 / 全生命周期 / 透明收费与质量
# ============================================================
class StudentProfileDetail(Base):
    """学生数字档案扩展：学术背景、语言成绩、经历、目标与优劣势（学生确认后生效）。"""

    __tablename__ = "student_profile_detail"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True, index=True)
    gpa: Mapped[str | None] = mapped_column(String(32))
    language_scores: Mapped[dict | None] = mapped_column(JSON)
    academic_background: Mapped[str | None] = mapped_column(Text)
    experiences: Mapped[list | None] = mapped_column(JSON)
    career_goal: Mapped[str | None] = mapped_column(String(255))
    target_country: Mapped[str | None] = mapped_column(String(64))
    target_major: Mapped[str | None] = mapped_column(String(128))
    strengths: Mapped[str | None] = mapped_column(Text)
    weaknesses: Mapped[str | None] = mapped_column(Text)
    source_notes: Mapped[str | None] = mapped_column(Text)
    confirmed_by_student: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentTeamMember(Base):
    """学生服务团队：主顾问 / 文书顾问 / 申请顾问 / AI 助手 / 班主任。"""

    __tablename__ = "student_team_member"
    __table_args__ = (
        UniqueConstraint("student_id", "user_id", "team_role", name="uk_student_team_member"),
    )

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # AI 助手可为 None
    team_role: Mapped[str] = mapped_column(String(32), nullable=False, default="consultant")
    is_primary: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    assigned_by: Mapped[int | None] = mapped_column(BigInteger)
    assigned_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentApplicationTask(Base):
    """申请任务/待办：负责人、截止时间、状态、操作记录（AI 纪要可生成待办草稿）。"""

    __tablename__ = "student_application_task"
    origin_key: Mapped[str | None] = mapped_column(String(80))

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    task_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="todo")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    result: Mapped[str | None] = mapped_column(Text)
    student_visible: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    reminder_sent_date: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentMaterial(Base):
    """申请材料库：成绩单/语言成绩/推荐信等，版本管理 + 来源 + 核验与提交状态。"""

    __tablename__ = "student_material"
    task_id: Mapped[int | None] = mapped_column(BigInteger)

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    material_type: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    file_url: Mapped[str | None] = mapped_column(String(512))
    content: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="student")
    verify_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    verify_note: Mapped[str | None] = mapped_column(Text)
    submit_status: Mapped[str] = mapped_column(String(16), nullable=False, default="not_submitted")
    submit_deadline: Mapped[date | None] = mapped_column(Date)
    is_current: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    previous_id: Mapped[int | None] = mapped_column(BigInteger)
    uploaded_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentApplicationEmail(Base):
    """申请邮箱协作授权：学生保留邮箱主体控制权，顾问经授权协助并同步重要往来。"""

    __tablename__ = "student_application_email"
    revision: Mapped[int] = mapped_column(Integer, default=1)

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger)
    email_address: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_type: Mapped[str] = mapped_column(String(16), nullable=False, default="student")
    authorization_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    authorization_scope: Mapped[str | None] = mapped_column(String(255))
    authorized_by: Mapped[int | None] = mapped_column(BigInteger)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentEmailDigest(Base):
    """申请邮箱重要往来摘要（截止/面试/补件/Offer 等），学生可确认已读。"""

    __tablename__ = "student_email_digest"
    task_id: Mapped[int | None] = mapped_column(BigInteger)

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger)
    email_account_masked: Mapped[str | None] = mapped_column(String(128))
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    sender_masked: Mapped[str | None] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    summary: Mapped[str | None] = mapped_column(Text)
    body_excerpt: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime | None] = mapped_column(DateTime)
    action_required: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    acknowledged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime)
    acknowledged_by: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    related_email_id: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentCommunicationRecord(Base):
    """沟通记录与 AI 纪要：学生日志/顾问纪要，AI 摘要人工核对后归档。"""

    __tablename__ = "student_communication_record"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="wechat")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime)
    recorded_by: Mapped[int | None] = mapped_column(BigInteger)
    participants: Mapped[str | None] = mapped_column(String(255))
    ai_summary: Mapped[str | None] = mapped_column(Text)
    ai_summary_confirmed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    todos: Mapped[list | None] = mapped_column(JSON)
    decisions: Mapped[list | None] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentDocumentStrategy(Base):
    """按项目制定的文书策略：项目关注能力、真实证据、核心主题、避免重复。"""

    __tablename__ = "student_document_strategy"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger)
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False, default="personal_statement")
    core_theme: Mapped[str | None] = mapped_column(String(255))
    target_abilities: Mapped[list | None] = mapped_column(JSON)
    evidence: Mapped[list | None] = mapped_column(JSON)
    avoid_duplication: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentCompetitivenessAnalysis(Base):
    """竞争力分析：学术基础/实践成果/专业匹配/差异化亮点/短板与补强，标注依据与不确定性。"""

    __tablename__ = "student_competitiveness_analysis"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger)
    summary: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict | None] = mapped_column(JSON)
    basis: Mapped[list | None] = mapped_column(JSON)
    uncertainty: Mapped[str | None] = mapped_column(Text)
    model_used: Mapped[str | None] = mapped_column(String(128))
    is_fallback: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()


class StudentAuthenticityCheck(Base):
    """材料/文书真实性审核：学生真实性声明、顾问一致性核对、来源记录与疑点。"""

    __tablename__ = "student_authenticity_check"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)  # document/material
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    student_declaration: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    declaration_text: Mapped[str | None] = mapped_column(Text)
    declaration_at: Mapped[datetime | None] = mapped_column(DateTime)
    consistency_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    issue_detail: Mapped[str | None] = mapped_column(Text)
    checked_by: Mapped[int | None] = mapped_column(BigInteger)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    source_evidence: Mapped[list | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentLifecycle(Base):
    """学生全生命周期阶段：规划/背景准备/申请准备/申请跟进/入学准备/海外成长。"""

    __tablename__ = "student_lifecycle"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True, index=True)
    current_stage: Mapped[str] = mapped_column(String(32), nullable=False, default="planning")
    stage_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentStageDeliverable(Base):
    """各阶段交付物与验收标准（学生验收）。"""

    __tablename__ = "student_stage_deliverable"
    revision: Mapped[int] = mapped_column(Integer, default=1)

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False, default="planning")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    acceptance_criteria: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    delivered_by: Mapped[int | None] = mapped_column(BigInteger)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime)
    accepted_by_student: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime)
    reject_reason: Mapped[str | None] = mapped_column(Text)
    evidence_url: Mapped[str | None] = mapped_column(String(512))
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentOffer(Base):
    """Offer 管理：录取结果、押金/接受截止、奖学金、学生决定。"""

    __tablename__ = "student_offer"
    revision: Mapped[int] = mapped_column(Integer, default=1)

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger)
    school: Mapped[str] = mapped_column(String(255), nullable=False)
    program: Mapped[str | None] = mapped_column(String(255))
    country: Mapped[str | None] = mapped_column(String(64))
    result_type: Mapped[str] = mapped_column(String(16), nullable=False, default="offer")
    scholarship: Mapped[str | None] = mapped_column(String(255))
    deposit_amount: Mapped[float | None] = mapped_column(Numeric(12, 2))
    deposit_deadline: Mapped[date | None] = mapped_column(Date)
    acceptance_deadline: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    offer_url: Mapped[str | None] = mapped_column(String(512))
    notes: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[date | None] = mapped_column(Date)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decided_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentPreDepartureItem(Base):
    """入学准备清单：签证/住宿/机票/保险/报到等，明确第三方服务方与费用责任边界。"""

    __tablename__ = "student_pre_departure_item"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    provider: Mapped[str | None] = mapped_column(String(255))
    estimated_cost: Mapped[float | None] = mapped_column(Numeric(12, 2))
    responsibility_note: Mapped[str | None] = mapped_column(Text)
    is_third_party: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    document_url: Mapped[str | None] = mapped_column(String(512))
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentOverseasResource(Base):
    """海外资源：校友社区/求职/实习/生活资源入口（合规转介，非承诺）。"""

    __tablename__ = "student_overseas_resource"

    id: Mapped[int] = _id()
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="community")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(String(512))
    provider: Mapped[str | None] = mapped_column(String(255))
    cost_note: Mapped[str | None] = mapped_column(String(255))
    is_third_party: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class ServiceCatalog(Base):
    """标准化服务目录：交付物/次数/修改轮次/边界/第三方费用/退款规则。"""

    __tablename__ = "service_catalog"

    id: Mapped[int] = _id()
    service_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="planning")
    description: Mapped[str | None] = mapped_column(Text)
    deliverables: Mapped[str | None] = mapped_column(Text)
    quantity_limit: Mapped[str | None] = mapped_column(String(128))
    revision_limit: Mapped[str | None] = mapped_column(String(128))
    third_party_fee_note: Mapped[str | None] = mapped_column(Text)
    refund_policy: Mapped[str | None] = mapped_column(Text)
    acceptance_criteria: Mapped[str | None] = mapped_column(Text)
    service_period: Mapped[str | None] = mapped_column(String(128))
    unit_price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentServiceContract(Base):
    """服务合同与收费透明：包含/不包含、额外收费触发、第三方费用、退款与验收标准。"""

    __tablename__ = "student_service_contract"
    revision: Mapped[int] = mapped_column(Integer, default=1)
    currency: Mapped[str] = mapped_column(String(3), default="CNY")
    decision: Mapped[str | None] = mapped_column(String(16))

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    service_id: Mapped[int | None] = mapped_column(BigInteger)
    service_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contract_no: Mapped[str | None] = mapped_column(String(64), unique=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    total_amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    discount_amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    final_amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    payment_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unpaid")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    contains: Mapped[list | None] = mapped_column(JSON)
    excludes: Mapped[list | None] = mapped_column(JSON)
    extra_charge_rules: Mapped[str | None] = mapped_column(Text)
    third_party_fee_note: Mapped[str | None] = mapped_column(Text)
    refund_terms: Mapped[str | None] = mapped_column(Text)
    acceptance_criteria: Mapped[str | None] = mapped_column(Text)
    student_confirmed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    signed_by_student: Mapped[int | None] = mapped_column(BigInteger)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentChargeItem(Base):
    """费用明细：服务/第三方/额外收费；额外收费须事前告知并经学生确认。"""

    __tablename__ = "student_charge_item"
    revision: Mapped[int] = mapped_column(Integer, default=1)
    currency: Mapped[str] = mapped_column(String(3), default="CNY")
    decision: Mapped[str | None] = mapped_column(String(16))
    terms_version: Mapped[int] = mapped_column(Integer, default=1)

    id: Mapped[int] = _id()
    contract_id: Mapped[int | None] = mapped_column(BigInteger)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    item_name: Mapped[str] = mapped_column(String(255), nullable=False)
    charge_type: Mapped[str] = mapped_column(String(16), nullable=False, default="service")
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0)
    trigger_condition: Mapped[str | None] = mapped_column(Text)
    notified_before_charge: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime)
    student_ack: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    evidence_url: Mapped[str | None] = mapped_column(String(512))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentSatisfaction(Base):
    """学生服务满意度评价。"""

    __tablename__ = "student_satisfaction"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    contract_id: Mapped[int | None] = mapped_column(BigInteger)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    comment: Mapped[str | None] = mapped_column(Text)
    survey_type: Mapped[str] = mapped_column(String(32), nullable=False, default="service")
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()


class StudentAccessLog(Base):
    """学生数据访问日志（严格角色权限与可追溯）。"""

    __tablename__ = "student_access_log"

    id: Mapped[int] = _id()
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    student_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource: Mapped[str | None] = mapped_column(String(128))
    result: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    ip: Mapped[str | None] = mapped_column(String(64))
    create_time: Mapped[datetime] = _ct()


class StudentOperationLog(Base):
    """关键业务操作留痕（操作人/时间/内容/对象）。"""

    __tablename__ = "student_operation_log"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    application_id: Mapped[int | None] = mapped_column(BigInteger)
    target_table: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(64))
    create_time: Mapped[datetime] = _ct()


class StudentLifeForumPost(Base):
    """生活支持学生社区帖子（贴吧式）：公开帖所有人可见可回复，私密帖仅作者可见。"""

    __tablename__ = "student_life_forum_post"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    country: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    visibility: Mapped[str] = mapped_column(String(16), nullable=False, default="public")  # public/private
    author_username: Mapped[str] = mapped_column(String(64), nullable=False)
    author_name: Mapped[str | None] = mapped_column(String(64))
    author_ip_country: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentLifeForumReply(Base):
    """生活支持学生社区回复：公开帖下所有人可见；回复人/楼主可删除（软删除）。"""

    __tablename__ = "student_life_forum_reply"

    id: Mapped[int] = _id()
    post_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    author_username: Mapped[str] = mapped_column(String(64), nullable=False)
    author_name: Mapped[str | None] = mapped_column(String(64))
    author_ip_country: Mapped[str | None] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentForumChatSetting(Base):
    __tablename__ = "student_forum_chat_setting"
    student_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    anti_harassment: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    show_online: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)


class StudentForumChatRead(Base):
    __tablename__ = "student_forum_chat_read"
    student_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    peer_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    read_through_id: Mapped[int] = mapped_column(BigInteger)


class StudentForumPrivateMessage(Base):
    """生活社区同学之间的一对一私信：仅收发双方可查看，同时归档到本机磁盘文件永久保存。"""

    __tablename__ = "student_forum_private_message"

    id: Mapped[int] = _id()
    sender_student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    receiver_student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    sender_username: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sensitive_terms: Mapped[str | None] = mapped_column(String(500))
    create_time: Mapped[datetime] = _ct()


class StudentAiUsageLog(Base):
    """学生智能助手大模型兜底调用台账（成本/质量指标）。"""

    __tablename__ = "student_ai_usage_log"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    scene: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    success: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(String(300))
    # P2 上下文与缓存命中指标（上下文长度、召回条数、摘要长度、缓存命中/未命中 token）
    context_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    context_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    memory_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_cache_hit_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt_cache_miss_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    create_time: Mapped[datetime] = _ct()


class StudentKnowledgeGap(Base):
    """学生提问未命中知识库、需老师确认的问题（知识缺口）。"""

    __tablename__ = "student_knowledge_gap"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    session_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    answer: Mapped[str | None] = mapped_column(Text)
    handled_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentChatFeedback(Base):
    """学生对智能助手回复的反馈（有用 / 需要改进）。"""

    __tablename__ = "student_chat_feedback"

    id: Mapped[int] = _id()
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    rating: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    comment: Mapped[str | None] = mapped_column(String(500))
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentComplaint(Base):
    """学生通过智能助手提交的投诉/反馈登记（M4-03 摘要与分类，老师后台处理）。"""

    __tablename__ = "student_complaint"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    session_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(16), nullable=False, default="其他")
    summary_source: Mapped[str] = mapped_column(String(16), nullable=False, default="rule")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    handler_id: Mapped[int | None] = mapped_column(BigInteger)
    handle_note: Mapped[str | None] = mapped_column(Text)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentChatSessionSummary(Base):
    """学生助手会话滚动摘要：会话级、规则提取，供后续对话装配上下文。"""

    __tablename__ = "student_chat_session_summary"

    id: Mapped[int] = _id()
    session_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True, index=True)
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 结构化摘要（目标/待办/偏好/事实/近期），规则或后续模型升级均落此字段
    summary_json: Mapped[dict | None] = mapped_column(JSON)
    through_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    # 记忆候选提取已经处理到的消息 id（异步扫描游标）
    curated_through_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="rule")
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentMemory(Base):
    """学生助手通用长期记忆：仅存学生明确表达/可确认的偏好、目标、事实与经历。

    心理/高危内容不进入本表；检索与查看必须按 student_id 隔离。
    """

    __tablename__ = "student_memory"

    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="fact")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False, default="user_explicit")
    source_message_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    importance: Mapped[float] = mapped_column(Float, nullable=False, default=0.5)
    sensitivity: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active", index=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime)
    supersedes_id: Mapped[int | None] = mapped_column(BigInteger)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    # 候选记忆：proposed 待学生确认；确认时间与候选原因便于追溯
    candidate_reason: Mapped[str | None] = mapped_column(String(200))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_recalled_at: Mapped[datetime | None] = mapped_column(DateTime)
    recall_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


# 新表清单（用于启动迁移）
class StudentDecision(Base):
    """按对象版本留存本人确认时的条款。"""
    __tablename__ = "student_decision"
    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, index=True)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    object_type: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[int] = mapped_column(BigInteger, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    snapshot: Mapped[dict] = mapped_column(JSON)
    create_time: Mapped[datetime] = _ct()


class StudentCarePreference(Base):
    __tablename__ = "student_care_preference"
    student_id: Mapped[int] = mapped_column(BigInteger,primary_key=True)
    mode: Mapped[str] = mapped_column(String(16),default="normal")
    quiet_start: Mapped[int] = mapped_column(Integer,default=22)
    quiet_end: Mapped[int] = mapped_column(Integer,default=8)
    timezone: Mapped[str] = mapped_column(String(40),default="Asia/Shanghai")
    use_scores: Mapped[int] = mapped_column(Integer,default=0)
    skip_date: Mapped[date | None] = mapped_column(Date)
    update_time: Mapped[datetime] = _ut()


class StudentOfferChange(Base):
    __tablename__ = "student_offer_change"
    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger, index=True)
    offer_id: Mapped[int] = mapped_column(BigInteger, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    original: Mapped[str] = mapped_column(String(16))
    requested: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reference: Mapped[str | None] = mapped_column(String(120))
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger)
    create_time: Mapped[datetime] = _ct()
    update_time: Mapped[datetime] = _ut()


class StudentCommunityAction(Base):
    __tablename__ = "student_community_action"
    result: Mapped[str | None] = mapped_column(String(300))
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    id: Mapped[int] = _id()
    student_id: Mapped[int] = mapped_column(BigInteger,index=True)
    action: Mapped[str] = mapped_column(String(16))
    target_type: Mapped[str] = mapped_column(String(16))
    target_id: Mapped[int] = mapped_column(BigInteger)
    peer_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16),default="pending")
    reason: Mapped[str | None] = mapped_column(String(300))
    create_time: Mapped[datetime] = _ct()


class StudentKnowledgeEvidence(Base):
    """已复核的证据段。未核实内容和旧版生活经验不自动入库。"""
    __tablename__="student_knowledge_evidence"
    id: Mapped[int] = _id()
    country: Mapped[str] = mapped_column(String(64), index=True)
    school: Mapped[str | None] = mapped_column(String(128),index=True)
    project: Mapped[str | None] = mapped_column(String(128),index=True)
    intake: Mapped[str | None] = mapped_column(String(32),index=True)
    topic: Mapped[str] = mapped_column(String(32),index=True)
    audience: Mapped[str] = mapped_column(String(255))
    excerpt: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer,index=True)
    source_url: Mapped[str] = mapped_column(String(512))
    reviewed_on: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)


NEW_TABLES = [
    StudentKnowledgeEvidence,
    StudentCarePreference, StudentCommunityAction, StudentOfferChange,
    StudentDecision,
    StudentChatSession,
    StudentChatMessage,
    StudentHighRiskAlert,
    StudentUpsellConsent,
    StudentUpsellLead,
    StudentReferral,
    StudentDeadlineSetting,
    StudentDeadlineReminderLog,
    StudentNotifyOutbox,
    StudentNotifyEvent,
    EmotionKnowledge,
    WellbeingContent,
    StudentChatFlow,
    StudentExamApplication,
    StudentCustomReminder,
    OverseasStudyPolicy,
    OverseasPromoVideo,
    StudentLifeInterest,
    StudentHumanHandover,
    StudentGuardianAuthorization,
    StudentProgressEvent,
    StudentProgressSlaLog,
    StudentDocument,
    StudentDocumentConfirmation,
    StudentConsultantHandover,
    # 五大痛点扩展
    StudentProfileDetail,
    StudentTeamMember,
    StudentApplicationTask,
    StudentMaterial,
    StudentApplicationEmail,
    StudentEmailDigest,
    StudentCommunicationRecord,
    StudentDocumentStrategy,
    StudentCompetitivenessAnalysis,
    StudentAuthenticityCheck,
    StudentLifecycle,
    StudentStageDeliverable,
    StudentOffer,
    StudentPreDepartureItem,
    StudentOverseasResource,
    ServiceCatalog,
    StudentServiceContract,
    StudentChargeItem,
    StudentSatisfaction,
    StudentAccessLog,
    StudentOperationLog,
    # 生活支持学生社区（贴吧式）
    StudentLifeForumPost,
    StudentLifeForumReply,
    StudentForumPrivateMessage, StudentForumChatSetting, StudentForumChatRead,
    # 学生助手知识检索：海外院校知识库
    OverseasSchoolKnowledge,
    # 学生智能助手关怀优化：大模型调用台账、知识缺口、回复反馈
    StudentAiUsageLog,
    StudentKnowledgeGap,
    StudentChatFeedback,
    StudentComplaint,
    # 学生助手上下文与记忆
    StudentChatSessionSummary,
    StudentMemory,
]
