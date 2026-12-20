"""退费只登记服务诉求。金额、资格及资金操作均不在此办理。"""
from datetime import timedelta
import re

from sqlalchemy import select

from clients import audit_write_or_raise, notify_send
from config import settings
from exceptions import ApiError
from models import (StudentChatMessage, StudentHighRiskAlert, StudentHumanHandover,
                    StudentInfo, StudentNotifyOutbox, StudentTeamMember, SysUser)
from services import assistant_policy as policy

TERM = r"退(?:费|款|钱|单|课|学费|培训费|报名费|掉)"
_TOPIC = re.compile(TERM)
_BARE = re.compile(r"(?:你好[呀啊]?[，,]?)?(?:请|麻烦)?(?:帮我|给我|替我)?(?:办理|申请)?"
                   r"退(?:费|款|钱|单|课|学费|培训费|报名费)[啊呀啦吧！!。]*")
_NO = re.compile(r"不(?:想|要|用|准备|打算|考虑|申请|需要|是|能|会|再|退)|没(?:有|想|打算|申请)|"
                 r"无需|取消退|别退|先不|暂不|放弃退|不予|算了|撤回退|已(?:经)?退")
_THIRD = re.compile(r"(?:同学|朋友|舍友|室友|家人|同事|别人|他|她|我妈|我爸|孩子|客户|学生)"
                    r"(?:的|说|问|让|想|要|在|打算|需要|申请|办理|退)|(?:代|帮|替)(?:同学|朋友|他|她|别人|我妈|我爸)|转述|有人说")
_WANT = re.compile(r"(?:我要|我想|我需要|我决定|我确定|要求|帮我|给我|请帮|打算|想要|希望|麻烦|请立即)"
                   r".{0,10}" + TERM + r"|^(?:我)?(?:现在|马上|立即)?(?:申请|办理|想|要|需要)" + TERM)
_ASK = re.compile(r"条件|怎么|如何|能否|可否|能不能|可不可以|可以|是否|能退|来得及|能申请|能办理|能帮|吗|如果|假如|假设|[?？]")
_INFO = re.compile(r"政策|流程|规则|规定|标准|是什么意思|了解|咨询|问问|进度|多久到账|到账|查一下|查询|多久|手续费|需要什么材料")
_CONFIRM = re.compile(r"(?:是的|是|确定|确认|对|对的|需要|请联系顾问|确认转接|继续办理)[啊呀吧！!。]*")
_DECLINE = re.compile(r"(?:不用了?|不要了?|不是|不需要了?|先不[用了]*|算了|只是问问|不退了)[！!。]*")
_REASON = re.compile(r"(?:因为|主要是|原因是)?.{0,8}(?:时间冲突|时间不合适|课程不合适|课程太难|没时间|没效果|太贵|预算不够|计划变了|服务不满意)[了啊呀。！!]*")


def level(content):
    text = re.sub(r"\s+", "", content or "")
    if not _TOPIC.search(text):
        return None
    if policy.declines_handover(text) or re.search(r"(?:别|不要|不用|无需|不必|拒绝)(?:再)?(?:联系我|打电话|转接|通知)", text):
        return "normal"
    if _BARE.fullmatch(text):
        return "high"
    result = "normal"
    for part in re.split(r"[，,。；;！!\n]|但是|不过|但", text):
        if not part or _THIRD.search(part):
            continue
        if not _TOPIC.search(part):
            if re.fullmatch(r"(?:我)?(?:现在|先|暂时)?(?:不办了|不用了|算了|不退了|只是问问|不需要了|不办理)", part):
                result = "normal"
            continue
        if _NO.search(part.replace("能不能", "能否").replace("可不可以", "可否")) or re.search(r"已(?:经)?申请|已(?:经)?办理", part):
            result = "normal"
            continue
        explicit = _WANT.search(part)
        if explicit and not re.search(r"如果|假如|假设|是否|能否|能不能|可否|可不可以|可以|条件|来得及|能.*吗|吗[?？]?$|要是|咨询|了解|想知道|想问", part):
            if not _INFO.search(part) or re.search(r"^我(?:想|要|需要)退(?:费|款)怎么", part):
                result = "high"
                continue
        if _INFO.search(part):
            continue
        if _BARE.fullmatch(part) and not _THIRD.search(text) and not _INFO.search(text) and not re.search(r"如果|假如|假设", text):
            result = "high"
        elif _ASK.search(part) and result != "high":
            result = "medium"
    return result


def continuation(db, session, message, text):
    """只读上轮的状态标记，限定同一学生、同一会话和短时有效窗口。"""
    reason = _REASON.fullmatch(text)
    if not settings.memory_enabled or not (_CONFIRM.fullmatch(text) or _DECLINE.fullmatch(text) or reason):
        return None
    last = db.execute(select(StudentChatMessage.role, StudentChatMessage.intent_code,
                             StudentChatMessage.create_time).where(
        StudentChatMessage.student_id == session.student_id, StudentChatMessage.session_id == session.id,
        StudentChatMessage.id < message.id, StudentChatMessage.id > (session.memory_after_id or 0),
    ).order_by(StudentChatMessage.id.desc()).limit(1)).first()
    if (not last or last.role != "assistant" or last.intent_code not in ("refund_prompt", "refund_open")
            or last.create_time < message.create_time - timedelta(minutes=15)):
        return None
    if reason:
        return "reason" if last.intent_code == "refund_prompt" else None
    if _DECLINE.fullmatch(text):
        return "declined" if last.intent_code == "refund_prompt" else None
    return "confirmed" if last.intent_code == "refund_prompt" else "status"


def _target(db, student):
    from services import psych_service as psych
    candidates = db.scalars(select(SysUser).join(StudentTeamMember, StudentTeamMember.user_id == SysUser.id).where(
        StudentTeamMember.student_id == student.id, StudentTeamMember.status == "active",
        StudentTeamMember.team_role.in_(("main_consultant", "consultant", "application_consultant")),
    ).order_by((StudentTeamMember.team_role == "main_consultant").desc(),
               StudentTeamMember.is_primary.desc(), StudentTeamMember.id.desc()))
    for target in candidates:
        if psych._staff_recipient(db, target):
            return target, "consultant"
    handler = psych.find_consultant(db, student)
    if handler:
        return handler, "consultant"
    return psych.resolve_handover_target(db, student)


def linked(db, alert):
    return db.scalar(select(StudentHumanHandover).where(
        StudentHumanHandover.student_id == alert.student_id,
        StudentHumanHandover.source_type == "business_risk",
        StudentHumanHandover.detail == f"refund:{alert.id}",
    ).order_by(StudentHumanHandover.id.desc()).limit(1).with_for_update().execution_options(populate_existing=True))


def alert_id(row):
    match = re.fullmatch(r"refund:([1-9]\d*)", row.detail or "") if row.source_type == "business_risk" else None
    return int(match[1]) if match else None


def _receipt(db, row):
    last = db.scalar(select(StudentNotifyOutbox).where(
        StudentNotifyOutbox.related_type == "student_human_handover",
        StudentNotifyOutbox.related_id == row.id, StudentNotifyOutbox.user_id == row.handover_user_id,
        StudentNotifyOutbox.notification_type == "refund_alert",
    ).order_by(StudentNotifyOutbox.id.desc()).limit(1).with_for_update())
    if not last:
        return "unassigned" if not row.handover_user_id else "unknown"
    return "simulation" if last.is_mock else last.status


def dispatch(db, student, risk, operator_id, *, status_only=False):
    from services import psych_service as psych
    # 同一学生的并发请求串行检查进行中的退费预警，通知中心另按转接编号幂等。
    db.scalar(select(StudentInfo.id).where(StudentInfo.id == student.id).with_for_update())
    alert = db.scalar(select(StudentHighRiskAlert).where(
        StudentHighRiskAlert.student_id == student.id, StudentHighRiskAlert.risk_type == "refund",
        StudentHighRiskAlert.source == "chat", StudentHighRiskAlert.status.in_(("pending", "following")),
    ).order_by(StudentHighRiskAlert.id.desc()).limit(1).with_for_update().execution_options(populate_existing=True))
    if alert is None:
        if status_only:
            return None
        alert, _ = psych.create_business_alert_if_needed(db, student, risk, operator_id=operator_id)
    row = linked(db, alert)
    if row is None and status_only:
        return None
    if not row and alert.notified:
        # 旧版本已经送达但没有显式关联编号，避免猜测接收人或再次派发。
        return {"status": alert.status, "dispatch_status": "unknown", "notified": False}
    state = _receipt(db, row) if row else "new"
    if not status_only and (not row or (row.status == "pending" and state in ("not_accepted", "unassigned"))):
        target, role = _target(db, student)
        if row is None:
            result = psych.open_handover(db, student, source_type="business_risk", reason=risk["reason"],
                                         detail=f"refund:{alert.id}", operator_id=operator_id,
                                         notify_user=target, notify_role=role)
            row = db.get(StudentHumanHandover, result["handover_id"])
            state = result["dispatch_status"]
        elif target and row.handover_user_id in (None, target.id):
            audit_write_or_raise(operator_id, "student_human_handover", "StudentHumanHandover",
                                 {"handover_id": row.id, "action": "retry_notification",
                                  "handover_user_id": target.id, "source_type": "business_risk"})
            row.handover_user_id, row.handover_role = target.id, role
            db.flush()
            receipt = psych._dispatch_support(db, row)
            state = "simulation" if receipt.get("is_mock") else receipt["send_status"]
        alert.teacher_id = row.handover_user_id
        if state == "sent":
            alert.notified = 1
            notify_send(db, user_id=student.user_id, notification_type="human_handover_started",
                        title="服务诉求已转交", content="已发送给工作人员，尚未确认接单。未提交退款申请。",
                        channels=["system"], target_url="/qimei/", related_type="student_human_handover",
                        related_id=row.id)
        db.flush()
    return {"handover_id": row.id, "status": row.status, "dispatch_status": state,
            "target_role": row.handover_role, "notified": state == "sent"}


def validate_follow(db, user, alert, status, record):
    """校验本人接单与关单审计，在业务预警审计也通过后由调用方统一提交。"""
    row = linked(db, alert)
    if not row:
        if not user.is_teacher:
            raise ApiError("无权处理该预警", http_status=403)
        return
    if row.handover_user_id != user.id:
        raise ApiError("仅当前接收人可跟进退费诉求", http_status=403)
    if row.status != "accepted" or alert.status not in ("pending", "following"):
        raise ApiError("需要先接单，已结案的诉求不能重复办理", http_status=409)
    if not record.strip():
        raise ApiError("请填写跟进结果", http_status=400)
    if status in ("resolved", "dismissed"):
        audit_write_or_raise(user.id, "student_human_handover", "StudentHumanHandover",
                             {"handover_id": row.id, "status": "closed", "alert_id": alert.id})
        return row
