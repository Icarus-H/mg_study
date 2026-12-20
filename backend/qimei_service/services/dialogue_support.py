"""学生助手的本地只读查询与多轮参数解析。"""
import re
from datetime import datetime, timedelta

from sqlalchemy import select, or_

from models import AcademicDeadline, StudentChatMessage, StudentHumanHandover, StudentNotifyOutbox
from services import schedule
from utils import now


def support_status(db, student_id):
    # 不调用派单或重试接口，不暴露人员、原始原因和后台分级。
    row = db.scalar(select(StudentHumanHandover).where(
        StudentHumanHandover.student_id == student_id,
        StudentHumanHandover.source_type.in_(("manual", "psych_crisis")),
    ).order_by(StudentHumanHandover.id.desc()).limit(1))
    if not row:
        return "没有查到可核实的转接记录。需要帮助时请直接联系负责老师。"
    receipt = db.scalar(select(StudentNotifyOutbox).where(
        StudentNotifyOutbox.notification_type == "human_handover",
        StudentNotifyOutbox.related_type == "student_human_handover",
        StudentNotifyOutbox.related_id == row.id,
        StudentNotifyOutbox.user_id == row.handover_user_id,
    ).order_by(StudentNotifyOutbox.id.desc()).limit(1))
    if row.status == "closed":
        state = "最近一笔转接已结束。"
    elif row.status == "accepted":
        state = "最近一笔转接已有工作人员接单。"
    elif receipt and receipt.is_mock:
        state = "演示环境未真实通知工作人员。"
    elif receipt and receipt.status == "sent":
        state = "最近一笔通知已发送，尚未确认工作人员接单。"
    else:
        state = "最近一笔转接已登记，尚未确认通知送达，请直接联系负责老师。"
    return state + "如有即时危险，请立即联系当地紧急服务，不要等待在线回复。"


def deadline_entry(db, student_id, ident):
    return db.scalar(select(AcademicDeadline).where(
        AcademicDeadline.id == ident,
        or_(AcademicDeadline.student_id == student_id, AcademicDeadline.student_id.is_(None)),
        AcademicDeadline.status != "done",
        AcademicDeadline.deadline > now(),
    ).with_for_update().execution_options(populate_existing=True))


def advance_preview(db, student_id, session_id, text):
    """只引用上一条可核验的单一教务结果。时间按教务库的北京时间计算。"""
    match = re.fullmatch(r"(?:请|帮我|请帮我)?(?:提前|(?:在)?(?:截止|考试|考)前)"
                         r"([一二两三四五六七八九十]|\d{1,2})(天|小时)提醒我(.*?)[。！]?", text.strip())
    if not match:
        return None
    number = int(match[1]) if match[1].isdigit() else {**schedule.DIGIT, "十": 10}[match[1]]
    if not number or not session_id or re.search(r"点|时区|时间|每天|每周|[:：]", match[3]):
        return {}
    previous = db.scalar(select(StudentChatMessage).where(
        StudentChatMessage.student_id == student_id, StudentChatMessage.session_id == session_id,
        StudentChatMessage.role == "assistant",
    ).order_by(StudentChatMessage.id.desc()).limit(1))
    if not previous or previous.intent_code != "academic_query":
        return {}
    # 匹配本系统两种教务列表的唯一条目，歧义、陈旧、改变语言或格式时均要求明确时间。
    lines = [s for s in previous.content.splitlines() if s.startswith("- ")]
    if len(lines) != 1:
        return {}
    line = lines[0]
    when = re.search(r"(?:）：|｜时间：)(\d{4}-\d\d-\d\d \d\d:\d\d)", line)
    if not when:
        return {}
    try:
        start = datetime.strptime(when[1], "%Y-%m-%d %H:%M")
    except ValueError:
        return {}
    rows = db.scalars(select(AcademicDeadline).where(
        or_(AcademicDeadline.student_id == student_id, AcademicDeadline.student_id.is_(None)),
        AcademicDeadline.status != "done", AcademicDeadline.deadline >= start,
        AcademicDeadline.deadline < start + timedelta(minutes=1),
    ))
    matches = [row for row in rows if line.startswith(("- "+row.title+"（", "- "+row.title+"｜类型："))]
    if len(matches) != 1:
        return {}
    item = matches[0]
    if ("论文" in text and item.deadline_type != "paper") or ("考试" in text and item.deadline_type != "exam"):
        return {}
    delta = timedelta(days=number) if match[2] == "天" else timedelta(hours=number)
    target = item.deadline - delta
    if target <= now():
        return {}
    return dict(title=match[3].strip(" ，,") or item.title, deadline_id=item.id,
                deadline_time=item.deadline.isoformat(), deadline_title=item.title,
                timezone=schedule.HOME, repeat_rule="once", remind_at=target.isoformat(sep=" "),
                local_time=target.isoformat(sep=" "))


def study_fields(text, country):
    result = {}
    current = re.search(r"(专科|本科|硕士|博士)(?:生)?(?:目前|现在)?(在读|已毕业|毕业)", text)
    if current:
        result.update(current_degree=current[1], stage="已毕业" if current[2]=="毕业" else current[2])
    target = re.search(r"(?:读|申请|目标(?:学历)?(?:是|为)?|想了解|考虑|攻读|推荐).{0,8}?(专科|本科|硕士|博士)(?!在读|毕业)", text)
    if target:
        result["target_degree"] = target[1]
    if country:
        result["country"] = country
    score = re.search(r"雅思\s*(\d+(?:\.\d+)?)", text)
    if score and 0 <= float(score[1]) <= 9 and float(score[1])*2 % 1 == 0:
        result["ielts"] = float(score[1])
    return result
