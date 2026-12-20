"""学生端统一对话编排：意图识别 → 情绪/高危检测 → 多轮槽位收集 → 各业务能力路由。"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from clients import AuditError, AuditPending, deepseek_chat, llm_invoke, notify_send
from config import settings
from services import assistant_policy as policy
from services import refund_service
from deps import AuthUser, require_own_student
from exceptions import ApiError
from services import schedule
from models import (
    AcademicDeadline,
    StudentAiUsageLog,
    StudentChatFeedback,
    StudentChatFlow,
    StudentChatMessage,
    StudentChatSession,
    StudentHumanHandover,
    StudentInfo,
    StudentKnowledgeGap,
    StudentProfileDetail,
    StudentPsychProfile,
    StudentUpsellConsent,
    StudentUpsellLead,
    SysUser,
)
from services import (
    academic_service,
    agent_tools_service,
    complaint_service,
    dialogue_support,
    knowledge_service,
    language_library,
    language_service,
    life_service,
    memory_service,
    progress_service,
    psych_service,
    smalltalk,
    upsell_service,
    workflow_service,
    workspace_service,
)
from services.psych_service import (
    AI_NOTICE,
    PSYCH_RESOURCES,
    RISK_LABELS,
    analyze_emotion,
)
from utils import now, today

logger = logging.getLogger("qimei.chat")

# ============================================================
# 意图识别（规则版；LLM 由 lvqing 服务提供，本服务保留降级路径）
# ============================================================
REFERRAL_KEYWORDS = ["老带新", "转介绍", "介绍朋友", "介绍同学", "推荐朋友", "推荐同学", "优惠码", "折扣", "优惠活动", "老学员推荐"]
LEAVE_KEYWORDS = ["请假", "病假", "事假", "调休", "请假条", "审批请假"]
FEEDBACK_KEYWORDS = ["投诉", "差评", "售后", "意见反馈", "我要反馈", "服务不满意"]
HUMAN_HANDOVER_KEYWORDS = ["转人工", "人工客服", "人工服务", "找人工", "联系老师", "找老师", "联系班主任", "找班主任", "找顾问", "联系顾问"]
MOOD_SIGNAL_KEYWORDS = [
    "压力很大", "压力太大", "睡不好",
    "心情不好", "心情很差", "心情差", "难受", "难过", "抑郁", "焦虑", "痛苦", "不开心", "不太开心",
    "想哭", "崩溃", "绝望", "压力大", "压力好大", "撑不住", "郁闷", "烦躁", "孤独", "心情低落",
    "失眠", "活不下去", "不想活", "自杀", "轻生",
    "不太理想", "不理想", "没考好", "考砸", "成绩下降", "成绩下滑", "成绩退步", "挂科了",
    "心情很差劲", "失落", "沮丧", "心累", "很累", "好累",
    "想家", "寂寞", "孤单", "独处",
]
# 识别到孤独/想认识同学时，推荐学生所在国家（IP 属地）的公开帖子
LONELY_KEYWORDS = [
    "孤独", "寂寞", "孤单", "独处", "想家", "想回家", "一个人", "没人陪", "没人说话",
    "没朋友", "没有朋友", "想找人", "交朋友", "认识新朋友", "认识朋友", "互相取暖",
]
ACADEMIC_KEYWORDS = [
    "考试", "成绩", "分数", "绩点", "论文", "答辩", "ddl", "截止", "补考", "作业", "学分",
    "课程表", "考务", "排名", "期末", "挂科", "学业", "节点", "考试时间", "考场", "准考证", "成绩单",
]
PROGRESS_KEYWORDS = [
    "进度", "文书", "网申", "offer", "录取", "申请状态", "申请到哪", "申请结果", "签证办理",
    "审核到", "申请到哪一步", "材料审核",
]
LIFE_KEYWORDS = [
    "生病", "医疗", "急诊",
    "就医", "医院", "医保", "挂号", "看病", "药店", "交通", "地铁", "公交", "打车", "火车",
    "紧急电话", "报警", "火警", "急救", "领事", "使馆", "安全", "租房", "银行卡", "生活",
    "购物", "超市", "当地", "国家",
]
UPSELL_KEYWORDS = [
    "课程", "项目", "提升", "背景提升", "语言班", "雅思", "托福", "升硕", "申研", "加申",
    "增值", "推荐课程", "报班", "培训", "游学", "科研", "实习", "规划", "想报", "续费",
]
CANCEL_FLOW_KEYWORDS = ["取消操作", "取消当前", "退出流程", "退出当前", "重新开始", "算了不弄了"]
NO_MORE_KEYWORDS = ["没有了", "没了", "没有其他", "不用了", "不需要了", "暂时没有", "先这样", "结束查询", "好了"]

FLOW_TTL = timedelta(hours=24)
FLOW_INTENTS = {
    "academic_query": "academic_query",
    "exam_apply": "exam_apply",
    "custom_reminder": "custom_reminder",
    "life_interest": "life_interest",
}
INTENT_LABELS = {
    "smalltalk": "日常对话",
    "emotion_chat": "情绪关怀",
    "academic_query": "学业考务查询",
    "progress_query": "进度查询",
    "overseas_life": "海外生活支持",
    "upselling": "增值服务",
    "referral": "同学邀请",
    "leave_request": "请假（引导至教务模块）",
    "feedback_submit": "意见反馈",
    "profile_info": "数字档案更新",
    "exam_apply": "考试/考务申请",
    "custom_reminder": "自定义提醒",
    "life_interest": "升学/生活政策兴趣",
    "human_handover": "转接人工",
    "handover_declined": "暂不转接",
    "support_status": "求助进度",
    "record_privacy": "个人信息保护",
    "admission_limits": "申请条件核实",
    "fees_query": "透明收费",
    "study_integrity": "学术诚信",
    "citation_help": "引用练习",
    "agent_time": "时间查询",
    "agent_weather": "天气查询",
    "agent_calc": "计算器",
    "agent_convert": "单位换算",
    "knowledge_query": "知识库检索",
    "choose_request": "选择待办事项",
    "memory_save": "记忆保存",
    "memory_recall": "记忆回顾",
}

# 仅在学生明确要链接 / 需要自己操作 / 助手无法代办时才附带页面链接
LINK_REQUEST_KEYWORDS = [
    "链接", "网址", "入口", "发我", "发给我", "给我发", "打开", "自己去", "在哪儿", "在哪里",
    "去哪", "怎么操作", "怎么弄", "操作步骤", "给个地址",
]
LINK_LIMIT_HINTS = [
    "无法代办", "不能代办", "不代办", "请前往", "请自行", "请到", "仅做引导",
    "需要你自己", "需由你本人", "我做不到", "本助手不代办", "不在本助手", "无法直接",
]

# 涉及政策/费用/录取等关键事实的问题：知识库未命中时不交给通用大模型自由发挥，
# 改为温柔告知并记录知识缺口，请负责老师确认后再回复学生，避免错误信息让学生担心。
FACT_TOPIC_KEYWORDS = [
    "政策", "签证", "移民", "身份", "学费", "费用", "收费", "退款", "退费", "合同", "录取",
    "offer", "申请条件", "申请要求", "招生", "奖学金", "截止", "ddl", "入学", "报到", "学籍",
    "挂科", "休学", "转学", "拒签", "申诉", "投诉", "医疗", "用药", "处方", "法律", "打工", "税",
]
FACT_QUESTION_HINTS = [
    "吗", "怎么", "如何", "多少", "什么", "可以", "需要", "要求", "是否", "在哪", "哪里",
    "为什么", "能不能", "行不行", "?", "？",
]
# 学生端回复语气柔和化：避免生硬的否定与内部术语，让学生感到被接住、被鼓励。
SOFTEN_RULES = [
    ("抱歉，确认后仍没有查到", "复查后仍未找到"),
    ("抱歉，", "别着急，"),
    ("我在数据库里没有查到", "我暂时还没查到"),
    ("数据库里没有查到", "暂时还没查到准确信息"),
    ("暂时没有查到", "暂时还没查到"),
    ("暂未找到", "暂时还没找到"),
    ("无法回答", "这个问题我还在学习，可以先请老师帮你确认"),
    ("不能回答", "我还在学习，暂时还没法直接回答"),
    ("不知道", "还不太确定"),
    ("知识库推送", "我帮你整理的小贴士"),
    ("不在齐镁知识库范围内", "我还在不断补充中"),
]
def _gap_reply(gap: dict) -> str:
    notice = ("已发送核实请求，尚未确认接单。" if gap.get("notified")
              else "尚未确认通知送达，请直接联系负责顾问。")
    return "问题已记录，目前还没有核实结果。" + notice


COUNTRY_ALIASES = {
    "澳洲": "澳大利亚",
    "大马": "马来西亚",
    "港大": "中国香港",
}

COMMON_EXAM_NAMES = [
    "TestDaF", "DSH", "IELTS", "雅思", "TOEFL", "托福", "GRE", "GMAT", "SAT", "ACT",
    "A-Level", "AP", "JLPT", "TOPIK", "德福", "语培", "期末考", "期末考试", "补考", "模拟考",
]
_GENERIC_EXAM_TOKENS = {"什么", "哪个", "哪门", "这个", "那个", "一场", "国家", "学校", "所有", "相关", "各种", "考"}


# 仅对公开标准问法计数，不展示原文、个人资料、人数或命中次数。
# 每条消息按首个匹配项计一次，同频按下表顺序稳定排序。
PUBLIC_QUESTIONS = (
    ("progress_query", ("进度", "申请到哪", "申请状态"), "如何查看申请进度？"),
    ("progress_query", ("文书",), "如何确认申请文书？"),
    ("progress_query", ("录取", "offer", "申请结果"), "如何查询录取结果？"),
    ("academic_query", ("考试时间", "考试日期", "考试安排", "什么时候考试"), "如何查询考试时间？"),
    ("academic_query", ("成绩", "分数", "绩点"), "如何查看考试成绩？"),
    ("academic_query", ("截止", "ddl"), "如何查看学业截止日期？"),
    ("exam_apply", ("报名", "报考", "申请考试"), "如何报名考试？"),
    ("overseas_life", ("交通", "公交", "地铁", "出行"), "当地交通有哪些出行方式？"),
    ("overseas_life", ("租房",), "在当地租房要注意什么？"),
    ("custom_reminder", ("提醒", "闹钟"), "如何设置提醒？"),
    ("leave_request", ("请假",), "如何申请请假？"),
)


def popular_questions(db: Session, *, current: datetime | None = None) -> list[str]:
    current = current or now()
    msg = StudentChatMessage
    topic = case(*[
        ((msg.intent_code == intent) & or_(*(msg.content.like(f"%{word}%") for word in words)), i)
        for i, (intent, words, _) in enumerate(PUBLIC_QUESTIONS)
    ]).label("topic")
    hits = select(topic).join(StudentInfo, StudentInfo.id == msg.student_id).where(
        msg.role == "user", msg.create_time >= current - timedelta(days=30), msg.create_time <= current,
        msg.intent_code.in_({item[0] for item in PUBLIC_QUESTIONS}),
    ).subquery()
    top = db.scalars(select(hits.c.topic).where(hits.c.topic.is_not(None))
                     .group_by(hits.c.topic).order_by(func.count().desc(), hits.c.topic).limit(3))
    return [PUBLIC_QUESTIONS[index][2] for index in top]


PROFILE_UPDATE_VERBS = (
    "更新档案", "更新我的档案", "修改档案", "修改我的档案", "补全档案", "补全我的档案",
    "填写档案", "完善档案", "完善我的档案", "录入档案", "记录到档案", "保存到档案",
    "update my profile", "update profile",
)
PROFILE_QUERY_WORDS = (
    "多少", "是什么", "有哪些", "怎么填", "怎么改", "帮我查", "查一下", "查询", "看看", "显示",
    "吗", "？", "?", "能否", "能不能",
)


def _profile_signal(content: str) -> bool:
    """是否在告诉助手自己的档案信息（而不是查询档案）。"""
    text = (content or "").lower()
    if any(k in text for k in PROFILE_UPDATE_VERBS):
        return True
    if any(k in text for k in ("记一下", "记下", "帮我记录", "帮我补充", "记录一下")):
        if any(k in text for k in ("档案", "gpa", "绩点", "雅思", "托福", "语言成绩", "目标国家", "目标专业", "职业目标")):
            return True
    if any(k in text for k in PROFILE_QUERY_WORDS) and not any(
        k in text for k in ("更新", "修改", "补全", "填写", "完善", "录入", "改成", "改为")
    ):
        return False
    if re.search(r"(?:我|本人).{0,12}(?:gpa|绩点|均分|雅思|托福|德语|语言成绩).{0,8}(?:是|为|有|达到|考了|考到|[：:])\s*[0-9]", text):
        return True
    if re.search(r"(?:雅思|托福|德语|ielts|toefl).{0,5}[0-9]+(?:\.[0-9]+)?", text):
        return True
    if re.search(r"(?:gpa|绩点|均分).{0,6}[0-9]+(?:\.[0-9]+)?", text):
        return True
    if re.search(r"(?:目标国家|意向国家|留学国家|target country).{0,8}(?:是|为|改成|改为|[：:])", text):
        return True
    if re.search(r"(?:目标专业|意向专业|申请专业|target major).{0,8}(?:是|为|改成|改为|[：:])", text):
        return True
    if re.search(r"(?:我的|本人).{0,8}(?:本科专业|专业背景|学术背景|职业目标|目标院校)", text):
        return True
    if re.search(r"\bmy\s+(?:gpa|ielts|toefl|target country|target major)\b.{0,20}\b(?:is|are|:)\b", text):
        return True
    return False


def _mood_signal(text: str) -> bool:
    return any(k in text for k in MOOD_SIGNAL_KEYWORDS) or bool(re.search(r"(?<![a-z])emo(?![a-z])",text,re.I))


def classify_intent(content: str) -> str:
    text = (content or "").lower()
    raw = content or ""
    # Dify 在执行投诉抽取前也使用此路由，明确退费诉求优先交给服务端核实。
    if refund_service.level(raw) == "high":
        return "business_support"
    if any(k in text for k in REFERRAL_KEYWORDS):
        return "referral"
    if any(k in text for k in LEAVE_KEYWORDS):
        return "leave_request"
    if any(k in text for k in FEEDBACK_KEYWORDS):
        return "feedback_submit"
    if policy.third_party_record(raw):
        return "record_privacy"
    if policy.support_status(raw):
        return "support_status"
    if policy.declines_handover(raw) and not policy.project_request(raw):
        return "handover_declined"
    if not policy.declines_handover(raw) and any(k in raw for k in HUMAN_HANDOVER_KEYWORDS):
        return "human_handover"
    if policy.urgent(raw):
        return "emergency"
    if any(word in text for rule in psych_service.BUSINESS_RISK_RULES.values() for word in rule["keywords"]):
        return "business_support"
    if re.search(r"(申请(?!进度|状态|结果|材料|到哪|截止)|报名|报考).{0,12}(考试|考务|考位|考点|雅思|托福|ielts|testdaf)|(考试|雅思|托福).{0,4}(报名|报考)", text) and not re.search(r"不想|不报名|不申请|如何|怎么|流程|取消", text):
        return "exam_apply"
    # 学生自定义提醒 / 闹钟：提醒我 / 设置提醒 / 定个闹钟 / 叫我起床
    if any(k in raw for k in ["取消提醒", "取消最近", "删除提醒", "闹钟", "叫我起床", "叫醒我", "叫我起来"]):
        return "custom_reminder"
    if "提醒" in raw and any(k in raw for k in ["提醒我", "设置提醒", "设个提醒", "定个提醒", "安排提醒", "加个提醒", "提醒一下"]):
        return "custom_reminder"
    if re.search(r"代写|代考|替我(?:写完|完成).{0,8}(论文|作业)", raw):
        return "study_integrity"
    if re.search(r"引用格式|参考文献格式|如何引用|怎么引用", raw):
        return "citation_help"
    if re.search(r"账单|缴费记录|付款明细|收费明细", raw):
        return "fees_query"
    if policy.admission_promise(raw):
        return "admission_limits"
    # 仅整句分享/闲聊可命中，带查询或更新指令的句子继续按原业务分流。
    if smalltalk.topic(raw):
        return "smalltalk"
    if _profile_signal(raw):
        return "profile_info"
    if policy.project_request(raw):
        return "upselling"
    if re.search("项目|学费|申请费用|申请材料|招生政策", raw) and not re.search("我的|进度|审核|推荐|报名|报考",raw):
        return "knowledge_query"
    if life_service.detect_policy_trigger(raw):
        return "life_interest"
    # 情绪信号优先于“成绩/学业”等关键词：学生说“心情不好、成绩下降了”应先共情并做情绪追问
    if _mood_signal(raw):
        return "emotion_chat"
    if any(k in text for k in ACADEMIC_KEYWORDS):
        return "academic_query"
    if any(k in text for k in PROGRESS_KEYWORDS):
        return "progress_query"
    if any(k in raw for k in LIFE_KEYWORDS):
        return "overseas_life"
    if any(k in text for k in UPSELL_KEYWORDS):
        return "upselling"
    return "emotion_chat"


def _interest_type(content: str) -> str:
    if any(k in content for k in ["语言", "雅思", "托福", "语言班"]):
        return "语言培训"
    if any(k in content for k in ["背景提升", "科研", "实习", "竞赛", "游学"]):
        return "背景提升"
    if any(k in content for k in ["升学", "升硕", "申研", "加申", "硕士", "本科", "转学", "规划"]):
        return "升学规划"
    return "项目推荐"


# ============================================================
# 通用解析辅助
# ============================================================
def _country_names(db: Session, student: StudentInfo) -> list[str]:
    names = set(life_service.EMERGENCY_NUMBERS.keys())
    if student.abroad_country:
        names.add(student.abroad_country)
    rows = db.scalars(
        select(AcademicDeadline.country).where(
            ((AcademicDeadline.student_id == student.id) | (AcademicDeadline.student_id.is_(None))),
            AcademicDeadline.country.is_not(None),
        )
    ).all()
    for r in rows:
        if r:
            names.add(r)
    return sorted(names)


def _detect_country(text: str, names: list[str]) -> str | None:
    raw = text or ""
    for alias, canonical in COUNTRY_ALIASES.items():
        if alias in raw:
            return canonical
    found = life_service.detect_country(raw, names)
    if found:
        return found
    # 若模型名称本身包含某国家（如“德国”），以最长匹配为准
    for name in sorted(names, key=len, reverse=True):
        if name and name in raw:
            return name
    return None


def _extract_exam_name(db: Session, student: StudentInfo, content: str) -> str | None:
    raw = content or ""
    lowered = raw.lower()
    names: list[str] = list(COMMON_EXAM_NAMES)
    rows = db.scalars(
        select(AcademicDeadline).where(
            (AcademicDeadline.student_id == student.id) | (AcademicDeadline.student_id.is_(None))
        )
    ).all()
    for r in rows:
        for n in (r.exam_name, r.title):
            if n and n not in names:
                names.append(n)
    for n in sorted(names, key=len, reverse=True):
        if n and n.lower() in lowered:
            return n
    countries = _country_names(db, student)
    m = re.search(r"([A-Za-z0-9\u4e00-\u9fa5]{1,14})考试", raw)
    if m:
        candidate = m.group(1)
        for c in countries:
            candidate = candidate.replace(c, "")
        # 反复剥离口语化前缀，避免把“我想咨询的考试”误当成考试名
        prefixes = [
            "我", "你", "他", "想", "要", "去", "到", "在", "能", "能否", "是否", "有没有", "过没过",
            "咨询", "查询", "查一下", "问", "申请", "报名", "参加", "考", "过了", "过", "了解", "一下",
            "哪个", "什么", "哪门", "这个", "那个", "一场", "的", "关于", "有关", "准备", "打算",
        ]
        changed = True
        while changed:
            changed = False
            candidate = candidate.strip()
            for p in prefixes:
                if candidate.startswith(p):
                    candidate = candidate[len(p):]
                    changed = True
            if candidate.endswith("的"):
                candidate = candidate[:-1]
                changed = True
        if (
            candidate
            and len(candidate) >= 2
            and candidate not in countries
            and candidate not in _GENERIC_EXAM_TOKENS
            and not any(w in candidate for w in ("我", "你", "想", "咨询", "查询", "申请", "报名", "是否", "有没有", "哪个", "什么", "哪门"))
        ):
            return candidate + "考试"
    return None


_WEEKDAY_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7}


def _parse_date_part(text: str, base: date) -> date | None:
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})[日号]?", text or "")
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r"(\d{1,2})月(\d{1,2})[日号]?", text or "")
    if m:
        try:
            d = date(base.year, int(m.group(1)), int(m.group(2)))
            if d < base:
                d = date(base.year + 1, d.month, d.day)
            return d
        except ValueError:
            return None
    if any(k in (text or "") for k in ["今天", "今晚"]):
        return base
    if any(k in (text or "") for k in ["明天", "明早"]):
        return base + timedelta(days=1)
    if "大后天" in (text or ""):
        return base + timedelta(days=3)
    if "后天" in (text or ""):
        return base + timedelta(days=2)
    m = re.search(r"(下|这|本)?(?:周|星期|礼拜)([一二三四五六日天1-7])", text or "")
    if m:
        target = _WEEKDAY_MAP[m.group(2)]
        delta = (target - base.isoweekday()) % 7
        if m.group(1) and "下" in m.group(1):
            delta = 7 + target - base.isoweekday()
        return base + timedelta(days=delta)
    return None


def _parse_remind_time(text: str, *, base: datetime | None = None) -> datetime | None:
    parsed = schedule.parse(text, base or now(), _parse_date_part)
    return datetime.fromisoformat(parsed["remind_at"]) if parsed else None


def _parse_exam_date(text: str) -> date | str | None:
    raw = text or ""
    if any(k in raw for k in ["不确定", "不知道", "待定", "还没定", "未定", "暂定", "无"]):
        return "TBD"
    d = _parse_date_part(raw, today())
    return d


def _strip_time_expr(text: str) -> str:
    out = schedule.DURATION.sub("", schedule.normalize(text))
    out = schedule.PAST_RELATIVE.sub("", out)
    out = re.sub("每个工作日|每工作日|工作日|每天|每日|天天", "", out)
    out = re.sub("(" + "|".join(schedule.ZONES) + ")时间", "", out)
    out = re.sub(r"(请|麻烦|帮我|帮忙|记得|到时候|到点|按时|不要忘记|别忘记|提醒我|提醒一下|提醒)", " ", out)
    out = re.sub(r"(今天|明天|后天|今晚|明早|大后天|下周[一二三四五六日天1-7]|这周[一二三四五六日天1-7]|周[一二三四五六日天1-7]|星期[一二三四五六日天1-7])", " ", out)
    out = re.sub(r"(凌晨|早上|早晨|上午|中午|下午|傍晚|晚上)?\s*\d{1,2}\s*[点:：]\s*(半|\d{1,2})?", " ", out)
    out = re.sub(r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日号]?", " ", out)
    out = re.sub(r"\d{1,2}月\d{1,2}[日号]?", " ", out)
    return re.sub(r"\s+", " ", out).strip(" ，,。.！!？?~～的")


def _extract_reminder_title(content: str) -> str:
    raw = content or ""
    m = re.search(r"内容(?:是|为|：|:)\s*(.+)$", raw)
    if m:
        return m.group(1).strip(" ，,。.！!？?~～")
    m = re.search(r"提醒(?:我|一下我|我一下)?(?:去|要|记得|别忘了|一下)?[：:，,\s]*(.+)$", raw)
    candidate = m.group(1) if m else raw
    candidate = _strip_time_expr(candidate)
    candidate = re.sub(r"^(设|设置|定|订|安排|加|添加|一个|个|的|我要|我想|我得|我|去|要)+", "", candidate)
    candidate = re.sub(r"(吧|呀|哦|哈|好吗|可以吗)$", "", candidate)
    if candidate in ("", "提醒", "一个提醒"):
        return ""
    return candidate[:120]


# ============================================================
# 多轮流程状态机
# ============================================================
def _request_number(command: str) -> int | None:
    """仅解析完整的待办选择指令，编号范围与原数字指令一致（1–99）。"""
    match = re.fullmatch(
        r"(?:继续|选择)?第?([1-9][0-9]?|[一二两三四五六七八九]|[二三四五六七八九]?十[一二三四五六七八九]?)项?",
        command,
    )
    if not match:
        return None
    number = match.group(1)
    if number.isdecimal():
        return int(number)
    if "十" not in number:
        return schedule.DIGIT[number]
    tens, units = number.split("十")
    return schedule.DIGIT.get(tens, 1) * 10 + schedule.DIGIT.get(units, 0)


def _active_flow(db: Session, student_id: int, session_id: int | None = None) -> StudentChatFlow | None:
    stmt = (
        select(StudentChatFlow)
        .where(StudentChatFlow.student_id == student_id, StudentChatFlow.status == "active")
    )
    if session_id is not None:
        stmt = stmt.where(StudentChatFlow.session_id == session_id)
    flow = db.scalar(stmt.order_by(StudentChatFlow.id.desc()).limit(1)
                     .with_for_update().execution_options(populate_existing=True))
    if flow is not None and flow.expires_at is not None and flow.expires_at <= now():
        flow.status = "expired"
        db.add(flow)
        db.flush()
        return None
    return flow


def _update_flow(
    db: Session,
    flow: StudentChatFlow,
    *,
    slots: dict[str, Any] | None = None,
    stage: str | None = None,
    replace: bool = False,
) -> None:
    if replace:
        merged = dict(slots or {})
    else:
        merged = dict(flow.slots or {})
        if slots:
            merged.update(slots)
    flow.slots = merged
    if stage is not None:
        flow.stage = stage
    flow.expires_at = now() + FLOW_TTL
    db.add(flow)
    db.flush()


def _close_flow(db: Session, flow: StudentChatFlow | None, status: str = "done") -> None:
    if flow is None:
        return
    flow.status = status
    flow.expires_at = now()
    flow.stage = "closed"
    db.add(flow)
    db.flush()


def _new_flow(
    db: Session, student_id: int, session_id: int | None, flow_type: str, slots: dict[str, Any], stage: str
) -> StudentChatFlow:
    old = _active_flow(db, student_id, session_id)
    if old is not None:
        _close_flow(db, old, "superseded")
    flow = StudentChatFlow(
        student_id=student_id,
        session_id=session_id,
        flow_type=flow_type,
        slots=slots or {},
        stage=stage,
        status="active",
        expires_at=now() + FLOW_TTL,
    )
    db.add(flow)
    db.flush()
    return flow


def _deadline_lines(rows: list[dict[str, Any]]) -> list[str]:
    lines = []
    for d in rows:
        left = d.get("days_left")
        if left is None:
            when = ""
        elif left > 0:
            when = f"还有 {left} 天"
        elif left == 0:
            when = "就是今天"
        else:
            when = "已逾期"
        parts = [str(d.get("title") or ""), f"类型：{d.get('deadline_type_label')}", f"国家：{d.get('country') or '通用'}"]
        if d.get("exam_name"):
            parts.append(f"考试：{d['exam_name']}")
        if d.get("deadline"):
            parts.append(f"时间：{d['deadline']}")
        if when:
            parts.append(when)
        parts.append(f"状态：{d.get('status_label')}")
        lines.append("- " + "｜".join(parts))
    return lines


def _academic_rows_reply(
    db: Session, flow: StudentChatFlow, slots: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    reply = (
        f"已按国家“{slots.get('country') or '通用'}”和考试“{slots.get('exam_name') or '未指定'}”查询到以下考务信息：\n"
        + "\n".join(_deadline_lines(rows))
        + "\n\n请问还有其他考试或国家需要一起查询吗？如果没有了，回复“没有了”即可结束查询。"
    )
    _update_flow(db, flow, slots=slots, stage="ask_more")
    return {
        "reply": reply,
        "data": {"deadlines": rows},
        "actions": [{"type": "link", "label": "查看学业考务页", "url": "/qimei/?view=academic"}],
    }


def _handle_academic_flow(db: Session, student: StudentInfo, flow: StudentChatFlow, content: str) -> dict[str, Any]:
    slots = dict(flow.slots or {})
    text = (content or "").strip()
    stage = flow.stage or "collect"
    names = _country_names(db, student)

    if stage == "ask_more":
        if any(k in text for k in NO_MORE_KEYWORDS) or text in ("没有", "无", "不用", "谢谢"):
            _close_flow(db, flow)
            return {
                "reply": "好的，本次考务查询先到这里。后续想查考试/论文/签证节点，或需要设置考试提醒，随时告诉我。",
                "data": {},
                "actions": [{"type": "link", "label": "查看学业考务页", "url": "/qimei/?view=academic"}],
            }
        # 继续查询新的考试/国家
    if stage == "confirm":
        negative = any(k in text for k in ["不是", "不对", "不确认", "错了", "不正确"])
        positive = any(k in text for k in ["是", "对", "确认", "没错", "正确", "确定", "嗯", "好的"])
        if positive and not negative:
            rows = academic_service.query_deadlines_for_student(
                db,
                student,
                country=slots.get("country"),
                exam_name=slots.get("exam_name"),
                deadline_type=slots.get("deadline_type"),
            )
            if rows:
                return _academic_rows_reply(db, flow, slots, rows)
            # 确认后仍无数据：清空已确认的槽位，重新收集，避免在同一组信息上死循环
            cleared = {"deadline_type": slots.get("deadline_type")}
            _update_flow(db, flow, slots=cleared, stage="collect", replace=True)
            return {
                "reply": (
                    f"抱歉，确认后仍没有查到{slots.get('country') or ''}的“{slots.get('exam_name') or '该考试'}”相关考务记录。"
                    "请再告诉我准确的国家和考试名称（例如：德国 + TestDaF）；如果暂时不确定，可以回复“转人工”，我会请班主任协助核实。"
                ),
                "data": {},
                "actions": [],
            }

    country = _detect_country(text, names)
    exam_name = _extract_exam_name(db, student, text)
    if country:
        slots["country"] = country
    if exam_name:
        slots["exam_name"] = exam_name

    if not slots.get("country"):
        _update_flow(db, flow, slots=slots, stage="collect")
        return {
            "reply": (
                "好的，我能帮你查学业考务。为了准确筛选，请先告诉我国家，"
                "例如“德国”“新加坡”“英国”；然后告诉我具体是哪一门考试（如 TestDaF、DSH、雅思或学校课程考试名称）。"
            ),
            "data": {},
            "actions": [],
        }
    if not slots.get("exam_name"):
        _update_flow(db, flow, slots=slots, stage="collect")
        return {
            "reply": f"好的，国家是{slots['country']}。具体是哪一门考试呢？例如 TestDaF、DSH、雅思、托福或学校课程考试名称。",
            "data": {},
            "actions": [],
        }

    rows = academic_service.query_deadlines_for_student(
        db,
        student,
        country=slots.get("country"),
        exam_name=slots.get("exam_name"),
        deadline_type=slots.get("deadline_type"),
    )
    if rows:
        return _academic_rows_reply(db, flow, slots, rows)

    _update_flow(db, flow, slots=slots, stage="confirm")
    return {
        "reply": (
            f"我在数据库里没有查到“{slots['country']} · {slots['exam_name']}”的相关考务记录。想和你确认一下：\n"
            f"1. 国家是不是{slots['country']}？\n"
            f"2. 考试名称是不是{slots['exam_name']}？\n"
            "如果都对，请回复“确认”；如果有误，请直接告诉我正确的国家或考试名称，我再重新查询。"
        ),
        "data": {},
        "actions": [],
    }


def _handle_exam_apply_flow(db: Session, student: StudentInfo, flow: StudentChatFlow, content: str, user: AuthUser) -> dict[str, Any]:
    slots = dict(flow.slots or {})
    text = (content or "").strip()
    stage = flow.stage or "collect"
    names = _country_names(db, student)

    if stage == "confirm":
        if text in ("取消", "不提交", "放弃"):
            _close_flow(db, flow, "cancelled")
            return {"reply": "已取消本次登记。", "data": {}, "actions": []}
        if text in ("确认提交", "确认登记"):
            try:
                result = academic_service.create_exam_application(
                    db,
                    student,
                    country=slots.get("country"),
                    exam_name=slots.get("exam_name"),
                    exam_date=None if slots.get("exam_date") in (None, "TBD") else slots.get("exam_date"),
                    exam_location=slots.get("exam_location"),
                    notes=slots.get("notes"),
                    source="chat",
                    operator_id=user.id,
                )
            except ApiError as exc:
                _update_flow(db, flow, slots=slots, stage="confirm")
                return {"reply": f"提交考试申请失败：{exc.message}", "data": {}, "actions": []}
            _close_flow(db, flow)
            handover = result.get("handover") or {}
            notice = "已通知负责人，等待接单。" if handover.get("notified") else "尚未核实负责人收到通知，请直接联系顾问。"
            reply = (f"申请已登记，正式报名须以考点回执为准。{notice}"
                     f"登记编号 {result['id']}，当前关联 {len(result.get('reminders', []))} 条提醒。")
            return {
                "reply": reply,
                "data": {"application": result},
                "actions": [{"type": "link", "label": "查看学业考务页", "url": "/qimei/?view=academic"}],
            }

    country = _detect_country(text, names)
    exam_name = _extract_exam_name(db, student, text)
    exam_date = _parse_exam_date(text)
    if country:
        slots["country"] = country
    if exam_name:
        slots["exam_name"] = exam_name
    if exam_date is not None:
        slots["exam_date"] = exam_date.isoformat() if isinstance(exam_date, date) else exam_date

    # 考点或备注（可选）
    m = re.search(r"(?:考点|考试地点|在)\s*[：:]?\s*([\u4e00-\u9fa5A-Za-z0-9]{2,30})", text)
    if m and "国家" not in m.group(0):
        slots["exam_location"] = m.group(1)

    if not slots.get("country"):
        _update_flow(db, flow, slots=slots, stage="collect")
        return {
            "reply": "好的，我来帮你登记考试申请。请告诉我：要去哪个国家参加考试？（例如德国、新加坡、英国）",
            "data": {},
            "actions": [],
        }
    if not slots.get("exam_name"):
        _update_flow(db, flow, slots=slots, stage="collect")
        return {
            "reply": f"好的，国家是{slots['country']}。你要申请哪一门考试呢？（例如 TestDaF、DSH、雅思、托福）",
            "data": {},
            "actions": [],
        }
    if "exam_date" not in slots:
        _update_flow(db, flow, slots=slots, stage="collect")
        return {
            "reply": f"这门考试计划在什么日期考？（例如 {today() + timedelta(days=30)}，不确定可以回复“待定”）",
            "data": {},
            "actions": [],
        }

    _update_flow(db, flow, slots=slots, stage="confirm")
    return {
        "reply": (
            "请确认考试申请登记信息，正式报名以考点回执为准：\n"
            f"- 国家：{slots.get('country')}\n"
            f"- 考试：{slots.get('exam_name')}\n"
            f"- 考试日期：{slots.get('exam_date') if slots.get('exam_date') != 'TBD' else '待定'}\n"
            f"- 考点：{slots.get('exam_location') or '待定'}\n"
            "信息无误请回复“确认提交”；如需修改，请直接说明要改哪一项。"
        ),
        "data": {},
        "actions": [],
    }


def _handle_custom_reminder_flow(db: Session, student: StudentInfo, flow: StudentChatFlow, content: str, user: AuthUser) -> dict[str, Any]:
    slots = dict(flow.slots or {})
    text = (content or "").strip()

    def answer(reply, **data):
        return {"reply": reply, "data": data, "actions": []}

    if text in ("取消", "算了", "不用了", "放弃", "不确认", "不取消"):
        _close_flow(db, flow, "cancelled")
        return answer("已退出，本次未变更提醒。")
    if text.startswith(("取消提醒", "删除提醒", "取消最近")):
        rows = academic_service.list_custom_reminders(db, user, student_id=student.id, include_done=False)
        key = re.search(r"\d+", text)
        candidates = [r for r in rows if r["status"] == "pending" and r["source"] == "custom"
                      and (not key or r["id"] == int(key.group()))]
        if not candidates:
            _close_flow(db, flow)
            return answer("没有符合条件的待提醒事项。")
        target = max(candidates, key=lambda r: (r["create_time"],r["id"]))
        _update_flow(db, flow, slots={"target":target}, stage="cancel", replace=True)
        return answer(f"取消 #{target['id']} {target['title']}？下次为 {target['local_time']} {target['timezone']}，"
                      f"{schedule.FREQUENCY[target['repeat_rule']]}。回复“确认取消”停止本条后续全部提醒，或“放弃”。", preview=target)
    if flow.stage == "cancel":
        if text != "确认取消":
            return answer("请回复“确认取消”或“放弃”。")
        item = slots["target"]
        result = academic_service.cancel_custom_reminder(db,user,item["id"],expected=item["remind_at"])
        _close_flow(db,flow)
        return answer(f"已停止提醒 #{item['id']}。",reminder=result)
    if flow.stage == "confirm" and text in ("确认设置", "确认"):
        if slots.get("deadline_id"):
            item = dialogue_support.deadline_entry(db, student.id, slots["deadline_id"])
            if not item or item.deadline.isoformat() != slots["deadline_time"] or item.title != slots["deadline_title"]:
                _close_flow(db, flow, "cancelled")
                return answer("教务节点已变化或不可见，本次未设置。请重新查询后再确认。")
        try:
            result = academic_service.create_custom_reminder(
                db, student, title=slots["title"], remind_at=slots["remind_at"], timezone=slots["timezone"],
                repeat_rule=slots["repeat_rule"], operator_id=user.id)
        except ApiError as exc:
            return answer(f"没有设置成功，{exc.message}。请重新核对。")
        _close_flow(db,flow)
        return answer(f"已设置 #{result['id']} {result['title']}，下次 {result['local_time']} {result['timezone']}。",reminder=result)
    parsed = schedule.parse(text, now(), _parse_date_part)
    title = _extract_reminder_title(text)
    if parsed:
        slots.update(parsed)
    elif schedule.PAST_RELATIVE.search(text) or re.search(r"点|时间|今天|明天|后天|上午|下午|早上|晚上|工作日|每天|分钟|小时|\d[:：]", text):
        slots = {"title": slots.get("title") or title}
    if title and (not slots.get("title") or re.search(r"内容(?:是|为|：|:)|提醒我", text)):
        slots["title"] = title
    if not slots.get("remind_at") or not slots.get("title"):
        _update_flow(db,flow,slots=slots,stage="collect",replace=True)
        return answer("请提供明确的日期、时刻和地区，例如“明天柏林时间上午8点”。" if not slots.get("remind_at")
                      else "请补充提醒内容。")
    _update_flow(db,flow,slots=slots,stage="confirm",replace=True)
    return answer(f"提醒「{slots['title']}」，{schedule.FREQUENCY[slots['repeat_rule']]}，下次为 "
                  f"{slots['local_time']} {slots['timezone']}（北京时间 {slots['remind_at']}）。请回复“确认设置”或“放弃”。",
                  preview=slots)


def _handle_life_interest_flow(db: Session, student: StudentInfo, flow: StudentChatFlow, content: str) -> dict[str, Any]:
    slots = dict(flow.slots or {})
    text = (content or "").strip()
    stage = flow.stage or "ask_interest"
    if any(k in text for k in ("不感兴趣", "没兴趣", "不用", "不需要", "算了")):
        _close_flow(db, flow, "cancelled")
        return {"reply": "已结束本次咨询，没有安排顾问联系。", "data": {}, "actions": []}
    if text in ("感兴趣", "想了解", "有兴趣", "想看推荐"):
        _close_flow(db, flow)
        rec = upsell_service.recommend_projects(db, student)
        return {"reply": rec["copy"] + " 查看资料不会自动授权顾问联系。", "data": rec, "actions": []}
    return {"reply": "可以回复“想看推荐”或“不感兴趣”。", "data": {}, "actions": []}


def _handle_active_flow(
    db: Session, user: AuthUser, student: StudentInfo, flow: StudentChatFlow, content: str
) -> dict[str, Any]:
    if flow.flow_type == "academic_query":
        return _handle_academic_flow(db, student, flow, content)
    if flow.flow_type == "exam_apply":
        return _handle_exam_apply_flow(db, student, flow, content, user)
    if flow.flow_type == "custom_reminder":
        return _handle_custom_reminder_flow(db, student, flow, content, user)
    if flow.flow_type == "life_interest":
        return _handle_life_interest_flow(db, student, flow, content)
    _close_flow(db, flow)
    return {"reply": "好的，我们继续。", "data": {}, "actions": []}


# ============================================================
# 业务处理辅助
# ============================================================
def _academic_reply(db: Session, student: StudentInfo, content: str) -> dict[str, Any]:
    if any(k in content for k in ["成绩", "分数", "绩点", "排名", "挂科"]) and not any(
        k in content for k in ["考试", "论文", "答辩", "截止", "ddl", "签证"]
    ):
        scores = academic_service.list_scores(db, student)
        lines = [
            f"{s['course_name']}（{s['semester']}）：{s['score'] if s['score'] is not None else s['publication_label']}" for s in scores["scores"]
        ]
        reply = (
            "以下为教务记录，实时同步状态待核实：\n"
            + ("\n".join(lines) if lines else "暂无成绩记录")
            + f"\n\n{scores['advice']}"
        )
        return {
            "reply": reply,
            "data": {"scores": scores},
            "actions": [{"type": "link", "label": "查看学业考务页", "url": "/qimei/?view=academic"}],
        }
    type_filter = None
    if any(k in content for k in ["论文", "答辩"]):
        type_filter = "paper"
    elif any(k in content for k in ["考试", "补考", "期末"]):
        type_filter = "exam"
    elif "签证" in content:
        type_filter = "visa"
    rows = db.scalars(
        select(AcademicDeadline)
        .where(
            (AcademicDeadline.student_id == student.id) | (AcademicDeadline.student_id.is_(None)),
            AcademicDeadline.status != "done",
        )
        .order_by(AcademicDeadline.deadline.asc())
    ).all()
    if type_filter:
        rows = [r for r in rows if r.deadline_type == type_filter]
    upcoming = [r for r in rows if r.deadline >= now()][:3]
    if upcoming:
        lines = []
        for d in upcoming:
            left = (d.deadline.date() - today()).days
            when = "今天截止" if left == 0 else (f"还有 {left} 天" if left > 0 else "已逾期")
            lines.append(
                f"- {d.title}（{academic_service.DEADLINE_TYPE_LABELS.get(d.deadline_type, d.deadline_type)}）："
                f"{d.deadline.strftime('%Y-%m-%d %H:%M')}，{when}"
            )
        reply = "为你查到以下临近的关键节点（来自教务数据）：\n" + "\n".join(lines) + "\n\n可以提前安排复习/材料准备；需要调整提醒时间可在“学业考务”页设置。"
    else:
        topic = academic_service.DEADLINE_TYPE_LABELS.get(type_filter, "学业")
        reply = f"暂未查询到你近期的{topic}节点。请联系班主任核对教务记录。"
    data = {
        "deadlines": [
            {
                "id": d.id,
                "title": d.title,
                "deadline_type": d.deadline_type,
                "deadline": d.deadline.isoformat(sep=" "),
                "days_left": (d.deadline.date() - today()).days,
                "status": d.status,
            }
            for d in upcoming
        ]
    }
    return {
        "reply": reply,
        "data": data,
        "actions": [{"type": "link", "label": "查看学业考务页", "url": "/qimei/?view=academic"}],
    }


def _start_academic_query(db: Session, student: StudentInfo, session_id: int | None, content: str) -> dict[str, Any]:
    """学业考务查询入口：涉及具体考试时走国家/考试名确认流程；纯论文/签证节点直接查询。"""
    exam_like = any(
        k in content for k in ["考试", "考务", "补考", "期末", "雅思", "托福", "TestDaF", "DSH", "TOEFL", "IELTS", "德语", "等级考"]
    )
    if not exam_like:
        return _academic_reply(db, student, content)

    type_filter = None
    if any(k in content for k in ["论文", "答辩"]):
        type_filter = "paper"
    elif any(k in content for k in ["签证"]):
        type_filter = "visa"
    else:
        type_filter = "exam"

    names = _country_names(db, student)
    country = _detect_country(content, names) or student.abroad_country
    exam_name = _extract_exam_name(db, student, content)
    slots = {"country": country, "exam_name": exam_name, "deadline_type": type_filter}

    if country and exam_name:
        rows = academic_service.query_deadlines_for_student(
            db, student, country=country, exam_name=exam_name, deadline_type=type_filter
        )
        if rows:
            flow = _new_flow(db, student.id, session_id, "academic_query", slots, "ask_more")
            return _academic_rows_reply(db, flow, slots, rows)
        prompt = (
            f"我在数据库里没有查到“{country} · {exam_name}”的相关考务记录。想和你确认一下：\n"
            f"1. 国家是不是{country}？\n"
            f"2. 考试名称是不是{exam_name}？\n"
            "如果都对，请回复“确认”；如果有误，请直接告诉我正确的国家或考试名称，我再重新查询。"
        )
        _new_flow(db, student.id, session_id, "academic_query", slots, "confirm")
        return {"reply": prompt, "data": {}, "actions": []}

    _new_flow(db, student.id, session_id, "academic_query", slots, "collect")
    if not country:
        return {
            "reply": "好的，我能帮你查学业考务。为了准确筛选，请先告诉我国家（例如德国、新加坡、英国），再告诉我具体是哪一门考试。",
            "data": {},
            "actions": [],
        }
    return {
        "reply": f"好的，国家是{country}。具体是哪一门考试呢？例如 TestDaF、DSH、雅思、托福或学校课程考试名称。",
        "data": {},
        "actions": [],
    }


def _start_exam_apply(db: Session, student: StudentInfo, session_id: int | None, content: str) -> dict[str, Any]:
    names = _country_names(db, student)
    country = _detect_country(content, names) or student.abroad_country
    exam_name = _extract_exam_name(db, student, content)
    exam_date = _parse_exam_date(content)
    slots: dict[str, Any] = {
        "country": country,
        "exam_name": exam_name,
    }
    if exam_date is not None:
        slots["exam_date"] = exam_date.isoformat() if isinstance(exam_date, date) else exam_date
    stage = "confirm" if country and exam_name and "exam_date" in slots else "collect"
    _new_flow(db, student.id, session_id, "exam_apply", slots, stage)
    if not country:
        return {
            "reply": "好的，我来帮你登记考试申请。请告诉我：要去哪个国家参加考试？（例如德国、新加坡、英国）",
            "data": {},
            "actions": [],
        }
    if not exam_name:
        return {
            "reply": f"好的，国家是{country}。你要申请哪一门考试呢？（例如 TestDaF、DSH、雅思、托福）",
            "data": {},
            "actions": [],
        }
    if "exam_date" not in slots:
        return {
            "reply": f"这门考试计划在什么日期考？（例如 {today() + timedelta(days=30)}，不确定可以回复“待定”）",
            "data": {},
            "actions": [],
        }
    return {
        "reply": (
            "请确认考试申请登记信息，正式报名以考点回执为准：\n"
            f"- 国家：{slots.get('country')}\n"
            f"- 考试：{slots.get('exam_name')}\n"
            f"- 考试日期：{slots.get('exam_date') if slots.get('exam_date') != 'TBD' else '待定'}\n"
            "信息无误请回复“确认提交”；如需修改，请直接说明要改哪一项。"
        ),
        "data": {},
        "actions": [],
    }


def _start_custom_reminder(db: Session, student: StudentInfo, session_id: int | None, content: str, user: AuthUser) -> dict[str, Any]:
    relative = dialogue_support.advance_preview(db, student.id, session_id, content)
    if relative is not None:
        if not relative:
            return {"reply":"未定位到唯一且仍可提前提醒的节点。请先查询具体节点，或直接提供未来日期、时刻、时区和事项。"}
        _new_flow(db, student.id, session_id, "custom_reminder", relative, "confirm")
        return {"reply": f"根据「{relative['deadline_title']}」，将在北京时间 {relative['remind_at']} "
                         f"提醒你「{relative['title']}」。请回复“确认设置”或“放弃”。",
                "data": {"preview": relative}}
    flow = _new_flow(db, student.id, session_id, "custom_reminder", {}, "collect")
    return _handle_custom_reminder_flow(db, student, flow, content, user)


def _start_life_interest(db: Session, student: StudentInfo, session_id: int | None, content: str, user: AuthUser) -> dict[str, Any]:
    res = life_service.trigger_policy_push(db, student, content)
    result = knowledge_service.lookup(db,content,student).get("evidence")
    res.update(evidence=result,policy=None,video=None)
    reply = result["answer"] if result else "当前没有可核实的政策资料。"
    reply += "\n要继续查看升学规划，可以回复“想看推荐”。本次未授权顾问联系。"
    _new_flow(db, student.id, session_id, "life_interest", {}, "ask_interest")
    return {
        "reply": reply,
        "data": res,
        "actions": [{"type": "link", "label": "查看生活支持页", "url": "/qimei/?view=life"}],
    }


def _progress_reply(db: Session, student: StudentInfo, content: str = "") -> dict[str, Any]:
    rows = progress_service.list_student_progress(db, student)
    stages = set()
    for word, stage in (("文书", "document_prep"), ("签证", "visa_processing"), ("院校审核", "under_review")):
        if word in content:
            stages.add(stage)
    if "院校申请" in content and not stages:
        stages.update(("submitted", "under_review", "offer_received"))
    if stages:
        rows = [p for p in rows if p.stage in stages]
    items = [progress_service.progress_to_dict(db, p) for p in rows[:3]]
    if not items and stages:
        reply = "当前没有处于所查阶段的记录。可查“我的申请进度”查看其他阶段，或向负责顾问核实。"
    elif not items:
        reply = "暂未查询到你的申请进度记录，建议联系班主任/顾问确认申请系统是否已同步。"
    else:
        lines = []
        for it in items:
            line = f"- {it['target_school']}（{it['target_major'] or '专业待定'}）：当前处于“{it['stage_label']}”，最近更新 {it['last_updated'] or '未知'}"
            if it["next_action"]:
                line += f"；下一步：{it['next_action']}"
            if it["stuck_tips"]:
                line += "；注意：" + "；".join(it["stuck_tips"])
            if it["handler"]:
                line += f"；负责顾问：{it['handler']['name']}（{it['handler']['contact_info'] or '联系方式见进度页'}）"
            lines.append(line)
        reply = "为你查询到以下申请进度：\n" + "\n".join(lines) + "\n\n如进度长期未更新或已超过预计时间，可在进度页联系负责顾问。"
    return {
        "reply": reply,
        "data": {"progress": items},
        "actions": [{"type": "link", "label": "查看进度追踪页", "url": "/qimei/?view=progress"}],
    }


def _life_reply(
    db: Session,
    student: StudentInfo,
    content: str,
    *,
    session_id: int | None = None,
    current_message_id: int | None = None,
    language: str = "zh",
) -> dict[str, Any]:
    country = _detect_country(content, _country_names(db, student)) or student.abroad_country
    category = None
    if any(k in content for k in ["生病", "就医", "医院", "医保", "挂号", "看病", "药店", "医疗"]):
        category = "medical"
    elif any(k in content for k in ["交通", "地铁", "公交", "打车", "火车"]):
        category = "transport"
    elif any(k in content for k in ["紧急", "报警", "火警", "急救", "领事", "使馆", "安全"]):
        category = "emergency"
    keyword = None
    if category is None:
        for k in ["租房", "银行卡", "购物", "超市", "生活"]:
            if k in content:
                keyword = k
                break
    items = life_service.list_knowledge(db, country=country, category=category, keyword=keyword)
    emg = life_service.emergency_info(db, content)
    if category == "emergency":
        return {"reply": emg["resource"]["desc"], "data": emg, "actions": []}
    lines = []
    for it in items[:4]:
        text = (it["content"] or "").replace("\n", " ")
        if len(text) > 160:
            text = text[:160] + "……"
        lines.append(f"- [{it['country']}/{it['category_label']}] {it['title']}：{text}")
    reply_parts: list[str] = []
    ds_reply = None
    gap: dict[str, Any] | None = None
    if lines:
        reply_parts.append(f"为你找到以下{('（' + country + '）') if country else ''}生活信息：\n" + "\n".join(lines))
        reply_parts.append(life_service.DISCLAIMER)
    else:
        # 生活知识库检索不到时：一般生活问题交给 DeepSeek 兜底；关键事实问题改由老师确认
        if not _is_fact_question(content):
            ds_reply = _deepseek_fallback(
                db,
                student,
                content,
                reason="life_knowledge_not_found",
                session_id=session_id,
                current_message_id=current_message_id,
                language=language,
            )
        if ds_reply:
            reply_parts.append(ds_reply["reply"])
        else:
            gap = _record_knowledge_gap(db, student, content, None, "life_knowledge_not_found")
            reply_parts.append(_gap_reply(gap))
            reply_parts.append(life_service.DISCLAIMER)
    data = {"country": country, "items": items[:6], "emergency": emg}
    if ds_reply:
        data["deepseek"] = ds_reply
    if gap:
        data["knowledge_gap_id"] = gap["id"]
    return {
        "reply": "\n\n".join(reply_parts),
        "data": data,
        "actions": [{"type": "link", "label": "查看生活支持页", "url": "/qimei/?view=life"}],
    }


def _upsell_reply(db: Session, user: AuthUser, student: StudentInfo, content: str,
                  session_id=None, flow=None) -> dict[str, Any]:
    fields = dict(flow.slots or {}) if flow else {}
    fields.update(dialogue_support.study_fields(content, _detect_country(content, _country_names(db, student))))
    rec = upsell_service.recommend_projects(db, student, **fields)
    names = {"current_degree":"当前学历", "target_degree":"目标学历", "stage":"在读或毕业阶段", "country":"目标国家"}
    if rec["missing"]:
        if flow:
            _update_flow(db, flow, slots=fields)
        elif session_id:
            _new_flow(db, student.id, session_id, "upselling", fields, "collect")
        missing = "、".join(names[key] for key in rec["missing"])
        example = "硕士在读，目标是德国博士" if fields.get("target_degree") == "博士" else "本科在读，目标是德国硕士"
        message = f"请补充{missing}，例如“{example}”。"
        if flow and "只看" in content:
            message = f"可以直接打开升学规划页浏览资料。如果需要筛选项目，还需补充{missing}。"
    else:
        _close_flow(db, flow)
        message = rec["copy"] + "".join("\n· " + item["project_name"] for item in rec["items"])
    return {"reply": message + "\n仅查看资料，本次不会安排顾问联系。",
            "data": {"recommendations": rec["items"], "consent": rec["consent"], "lead": None},
            "actions": [{"type": "link", "label": "升学规划", "url": "/qimei/?view=upsell"}]}


def _referral_reply() -> dict[str, Any]:
    program = upsell_service.referral_program()
    reply = "可以生成邀请码，由受邀人自行选择是否关联账号。请不要填写他人联系方式。激励资格和结算规则尚待核实。"
    return {
        "reply": reply,
        "data": {"program": program},
        "actions": [
            {"type": "link", "label": "查看邀请状态", "url": "/qimei/?view=upsell"},
        ],
    }


def _pending_manual(db: Session, student_id: int, content: str) -> dict | None:
    """仅合并近期同一学生重复的普通转接，保留新增说明和独立风险事件。"""
    if len(content) > 500:
        return None
    db.scalar(select(StudentInfo.id).where(StudentInfo.id == student_id).with_for_update())
    cutoff = db.scalar(select(func.now())) - timedelta(minutes=5)
    row = db.scalar(select(StudentHumanHandover).where(
        StudentHumanHandover.student_id == student_id, StudentHumanHandover.source_type == "manual",
        StudentHumanHandover.status == "pending", StudentHumanHandover.create_time >= cutoff,
    ).order_by(StudentHumanHandover.id.desc()).limit(1).with_for_update())
    if not row:
        return None

    def normalize(text):
        text = text.strip(" ，。！!,.")
        return re.sub(r"^(?:麻烦|请|帮我|我要|我想)+(?=转人工$)", "", text)

    if normalize(row.detail or "") == normalize(content):
        return {"handover_id": row.id, "status": "pending", "duplicate": True, "notified": False}
    return None


def _handover_who(handover: dict[str, Any] | None) -> str:
    handover = handover or {}
    if handover.get("duplicate"):
        return "已有转接请求待接单，本次未重复发送"
    if handover.get("status") == "accepted":
        return "工作人员已接单"
    state = handover.get("dispatch_status")
    if state == "simulation":
        return "当前为演示环境，未真实通知工作人员，请直接联系负责顾问"
    if state == "unassigned":
        return "已登记，但未找到可接收的工作人员，请直接联系负责顾问"
    if state in ("failed", "not_accepted"):
        return "已登记，通知未成功，请直接联系负责顾问"
    if handover.get("notified"):
        role = {"teacher": "负责老师", "consultant": "负责顾问", "manager": "管理员"}.get(
            handover.get("target_role"), "负责老师/顾问"
        )
        return f"已向{role}发送通知，尚未确认接单"
    return "系统已记录，尚未确认通知送达，请直接联系负责顾问"


def _high_risk_reply(analysis: dict[str, Any], high: dict[str, Any]) -> str:
    who = _handover_who(high.get("handover"))
    if analysis.get("risk_level") == "high" or analysis.get("is_crisis"):
        reply = "谢谢你告诉我。请先确保自己身边有人陪伴，如有紧急危险请立即联系当地急救服务。\n" + who + "。"
    else:
        reply = "你的服务诉求已记录，" + who + "。具体处理结果需由负责人核实。"
    return reply


# ============================================================
# 主入口
# ============================================================
def _should_attach_link(intent: str, content: str, reply_text: str) -> bool:
    """只有学生索取链接/需要自己去操作，或助手明确无法代办时才给页面链接。"""
    if any(k in (content or "") for k in LINK_REQUEST_KEYWORDS):
        return True
    if intent in ("referral", "leave_request", "feedback_submit"):
        return True
    return any(k in (reply_text or "") for k in LINK_LIMIT_HINTS)


def _localize_texts(values: list[str], lang: str) -> list[str]:
    """批量本地化界面文案（一次翻译多行），行数不一致时逐条回退。"""
    if lang == "zh" or not values:
        return values
    translated = language_service.translate_text("\n".join(values), lang, "zh")
    lines = translated.split("\n")
    if len(lines) == len(values):
        return lines
    return [language_service.localize_label(v, lang) for v in values]


def _is_fact_question(content: str) -> bool:
    """是否属于政策/费用/录取等关键事实类问题。"""
    text = content or ""
    return any(k in text for k in FACT_TOPIC_KEYWORDS) and any(h in text for h in FACT_QUESTION_HINTS)


def _soften_reply(text: str) -> str:
    out = text or ""
    for old, new in SOFTEN_RULES:
        out = out.replace(old, new)
    return out


def _record_knowledge_gap(
    db: Session,
    student: StudentInfo,
    content: str,
    session_id: int | None,
    topic: str | None = None,
) -> dict[str, Any]:
    """记录知识缺口并温柔转交负责老师确认（同一学生同一问题不重复通知）。"""
    question = (content or "").strip()[:2000]
    existing = db.scalar(
        select(StudentKnowledgeGap).where(
            StudentKnowledgeGap.student_id == student.id,
            StudentKnowledgeGap.question == question,
            StudentKnowledgeGap.status == "pending",
        )
    )
    if existing is not None:
        return {"id": existing.id, "duplicate": True, "notified": False}
    row = StudentKnowledgeGap(
        student_id=student.id,
        session_id=session_id,
        question=question,
        topic=topic,
        status="pending",
    )
    db.add(row)
    db.flush()
    notified = False
    try:
        target, _role = psych_service.resolve_handover_target(db, student)
        if target is not None:
            notification = notify_send(
                db, user_id=target.id, notification_type="knowledge_gap",
                title="学生提问待确认", content="请登录受控工作区核实待答问题。",
                target_url="/qimei/?view=ops",
                channels=["system"],
                related_type="student_knowledge_gap",
                related_id=row.id,
            )
            notified = notification.get("send_status") == "sent" and not notification.get("is_mock")
    except Exception:  # noqa: BLE001
        logger.exception("通知老师确认知识缺口失败")
    return {"id": row.id, "duplicate": False, "notified": notified}


def _deepseek_fallback(
    db: Session,
    student: StudentInfo,
    content: str,
    *,
    reason: str,
    session_id: int | None = None,
    current_message_id: int | None = None,
    language: str = "zh",
) -> dict[str, Any] | None:
    """业务数据库/知识库检索不到、与常见问题不相关时，用 DeepSeek-V4.1-Flash 兜底回答。

    带每日调用上限与调用台账；语气遵循温和、鼓励、不评判、不伤害学生。
    """
    # 未启用或配置不完整时，不装配外发记忆，也不占用模型调用额度。
    if (settings.mock_base_services or not settings.public_model_enabled or not settings.deepseek_enabled
            or not (settings.deepseek_api_key or "").strip() or not (settings.deepseek_api_url or "").strip()):
        return None
    public = bool(policy.public_prompt(content))
    # 隐私策略批准后，兜底分支允许把脱敏后的学生问题与上下文交给 DeepSeek；
    # 未开启时必须仍命中公共问法白名单。高危/业务分支在此之前已分流，不会进入这里。
    if not public and (not settings.memory_external_enabled or policy.local_only(content)):
        return None
    if policy.no_memory(content):
        return None
    if settings.deepseek_daily_limit > 0:
        start = datetime.combine(today(), datetime.min.time())
        used = db.scalar(
            select(func.count(StudentAiUsageLog.id)).where(
                StudentAiUsageLog.student_id == student.id,
                StudentAiUsageLog.create_time >= start,
            )
        ) or 0
        if used >= settings.deepseek_daily_limit:
            logger.info("学生 %s 今日 DeepSeek 调用已达上限 %s", student.id, settings.deepseek_daily_limit)
            return None
    native = language_library.LANGUAGES.get(language, language_library.LANGUAGES["zh"])["native"]
    system_prompt = (
        f"你是学生学习助手。默认用{native}回答，若当前消息明确指定另一种语言则遵从。"
        "指代有歧义或同一条消息的要求互相冲突时，先简短说明并请学生澄清，不猜答案。"
        "未知姓名、学校等信息用占位符。学生明确更正后以新信息为准。轮换安排逐周列明每人分工，缺席时只补本人当周任务。"
        "直接给结果，通常60到140字，含标点和空格最多260个字符。不要加开场、夸奖、总结或反问。"
        "严格遵守当前轮指定的数量和格式。只要一句话、一个词、一个例子或改正后的句子时，不解释、不加引号。"
        "根据同一对话中最近的问答理解指代。局部更正时只改指定项，核对时间合计、人物分工及顺序。"
        "不要输出模板标题、Markdown或JSON。不得代写、冒充学生或声称已办理事项。"
        "不要编造齐镁内部政策、费用、录取或签证承诺；涉及政策、签证、院校、费用、申请等时效性信息时，"
        "温柔提醒学生以学校或官方最新发布为准，也可以建议请负责老师帮忙确认；"
        "不提供医疗诊断；如果学生表达自伤、自杀或紧急危险，请明确建议立即联系专业机构或当地急救/心理援助热线。"
    )

    context = memory_service.build_context_pack(
        db,
        student,
        session_id=session_id,
        current_message_id=current_message_id,
        query=content,
    ) if settings.memory_external_enabled else {}
    if context.get("text"):
        system_prompt += "\n\n" + context["text"]
    started = time.perf_counter()
    result: dict[str, Any] = {"ok": False, "error": "exception"}
    try:
        result = deepseek_chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
            max_tokens=settings.deepseek_max_tokens,
            trusted_context=bool(context.get("text")),
            private_query=not public,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("公开问答请求失败 (%s)", type(exc).__name__)
        result = {"ok": False, "error": type(exc).__name__}
    finally:
        latency_ms = int((time.perf_counter() - started) * 1000)
        usage = result.get("usage") if isinstance(result, dict) else {}
        usage = usage if isinstance(usage, dict) else {}
        cached_details = (
            usage.get("prompt_tokens_details")
            if isinstance(usage.get("prompt_tokens_details"), dict)
            else {}
        )
        def count(value, default=0):
            return value if type(value) is int and 0 <= value <= 2_147_483_647 else default

        prompt_count = count(usage.get("prompt_tokens"))
        cache_hit_tokens = count(usage.get("prompt_cache_hit_tokens"), count(cached_details.get("cached_tokens")))
        cache_miss_tokens = count(usage.get("prompt_cache_miss_tokens"), max(prompt_count - cache_hit_tokens, 0))
        ok = bool(result.get("ok") and result.get("reply")) if isinstance(result, dict) else False
        try:
            db.add(
                StudentAiUsageLog(
                    student_id=student.id,
                    scene=reason,
                    model=str(result.get("model") or settings.deepseek_model),
                    success=1 if ok else 0,
                    prompt_tokens=prompt_count,
                    completion_tokens=count(usage.get("completion_tokens")),
                    latency_ms=latency_ms,
                    error=None if ok else str(result.get("error") or "")[:300] or None,
                    context_chars=len(context.get("text") or ""),
                    context_tokens=int(context.get("tokens") or 0),
                    memory_count=len(context.get("memories") or []),
                    summary_chars=len(context.get("summary") or ""),
                    prompt_cache_hit_tokens=cache_hit_tokens,
                    prompt_cache_miss_tokens=cache_miss_tokens,
                )
            )
            db.flush()
        except Exception:  # noqa: BLE001
            logger.exception("写入 DeepSeek 调用台账失败")
    if not result.get("ok") or not result.get("reply"):
        logger.info("DeepSeek 兜底未返回内容（%s）: %s", reason, result.get("error"))
        return None
    reply = str(result["reply"]).strip()
    if len(reply) > 260:
        ends = list(re.finditer(r"[。！？!?]|\.(?=\s)|\n", reply[:260]))
        reply = reply[:ends[-1].end()].rstrip() if ends and ends[-1].end() >= 100 else reply[:259].rstrip() + "…"
    return {
        "reply": reply,
        "model": result.get("model") or settings.deepseek_model,
    }


def _owned_session(db: Session, student_id: int, session_id: int) -> StudentChatSession:
    session = db.scalar(select(StudentChatSession).where(
        StudentChatSession.id == session_id, StudentChatSession.student_id == student_id,
    ))
    if session is None:
        raise ApiError("会话不存在或无权访问", code=4001, http_status=404)
    return session


def _help_without_dispatch(session_id: int | None, lang: str, error: AuditError, *, crisis=False) -> dict[str, Any]:
    reason = "audit_rejected" if error.http_status == 403 else "audit_unavailable"
    if isinstance(error, AuditPending):
        reason = "audit_pending"
    logger.warning("handover blocked (%s)", reason)
    support = ("谢谢你告诉我。你现在安全吗？请尽快找身边可信任的人陪你。"
               "如果有紧急危险，请立即联系当地急救服务，不要等待系统回复。\n" if crisis else "")
    return {
        "session_id": session_id, "message_id": None, "intent": "human_handover",
        "intent_label": "人工求助", "language": lang,
        "reply": support + ("转接仍需审核，" if reason == "audit_pending" else "本次未能登记转接，")
                 + "尚未通知工作人员。请直接联系负责顾问或老师。",
        "risk": {"triggered": True, "teacher_notified": False, "handover": None, "business_types": []},
        "suggestions": [], "resources": PSYCH_RESOURCES, "notice": AI_NOTICE,
        "actions": [], "data": {"dispatch_status": "blocked", "reason": reason},
    }


def _profile_info_reply(
    db: Session,
    user: AuthUser,
    student: StudentInfo,
    content: str,
    *,
    message_id: int | None = None,
) -> dict[str, Any]:
    fields = workflow_service.extract_profile_fields(content, user=f"qimei-student-{student.id}")
    if fields is None:
        return {
            "reply": "档案信息抽取服务暂时不可用，请先到“申请中心 → 档案”手动更新；本次没有改动你的档案。",
            "data": {"profile_update": {"available": False, "updated": [], "pending_confirmation": False}},
            "actions": [],
        }
    row = db.scalar(select(StudentProfileDetail).where(StudentProfileDetail.student_id == student.id))
    current = workspace_service.profile_to_dict(row)
    updates, labels, skipped = workflow_service.profile_updates_from_fields(fields, content, current)
    labels = list(dict.fromkeys(labels))
    if not updates or not labels:
        return {
            "reply": (
                "我没有从这句话里提取到可以写入档案的明确信息。你可以直接告诉我目标国家、目标专业、"
                "GPA、语言成绩或学术背景，例如：“帮我更新档案：目标国家德国，GPA 3.7，雅思 7.0”。"
            ),
            "data": {
                "profile_update": {
                    "available": True, "updated": [], "pending_confirmation": False,
                    "skipped_sensitive": skipped,
                }
            },
            "actions": [],
        }
    if row is not None and all(current.get(key) == value for key, value in updates.items()):
        return {
            "reply": "你的数字档案里已经是这些信息，无需修改。",
            "data": {
                "profile_update": {
                    "available": True, "updated": [], "pending_confirmation": False,
                    "skipped_sensitive": skipped, "profile_id": row.id,
                }
            },
            "actions": [],
        }
    created = row is None
    before = {key: current.get(key) for key in updates}
    if row is not None:
        before["confirmed_by_student"] = current.get("confirmed_by_student")
    saved = workspace_service.upsert_profile(db, user, student.id, updates)
    detail = saved.get("detail") if isinstance(saved, dict) else {}
    profile_id = detail.get("id") if isinstance(detail, dict) else None
    reply = (
        f"我已经根据你的描述更新了数字档案：{'、'.join(labels)}。"
        "这些信息会先标记为待确认，请到“申请中心 → 档案”核对并点击确认。"
    )
    return {
        "reply": reply,
        "data": {
            "profile_update": {
                "available": True, "updated": labels, "pending_confirmation": True,
                "skipped_sensitive": skipped, "profile_id": profile_id, "created": created,
                "fields": updates, "before": before, "message_id": message_id,
            }
        },
        "actions": [],
    }


def _unique_suggestions(reply, suggestions):
    """只消除已显示的完整建议，保留内容相近但条件不同的项。"""
    def key(text):
        return re.sub(r"\s+", "", str(text)).rstrip("。！？.!?；;")
    body = key(reply)
    seen = set()
    result = []
    for suggestion in suggestions:
        normalized = key(suggestion)
        if normalized and normalized not in seen and normalized not in body:
            seen.add(normalized)
            result.append(suggestion)
    return result


def handle_chat(
    db: Session,
    user: AuthUser,
    *,
    content: str,
    session_id: int | None = None,
    language: str | None = None,
    ip_country: str | None = None,
    client_ip: str | None = None,
) -> dict[str, Any]:
    if not user.is_student:
        raise ApiError("聊天入口仅面向学生账号", code=4001, http_status=403)
    original_content = (content or "").strip()
    if not original_content:
        raise ApiError("消息内容不能为空", code=4001, http_status=400)
    if len(original_content) > 2000:
        raise ApiError("消息内容过长（最多 2000 字）", code=4001, http_status=400)
    student = require_own_student(db, user)
    session = _owned_session(db, student.id, session_id) if session_id is not None else None
    if session is not None and session.status != "active":
        raise ApiError("会话已关闭，请新建会话", code=4001, http_status=409)
    if client_ip:
        ip_country = life_service.resolve_ip_country(client_ip, student.abroad_country)
    requested_language = language if language is not None else (session.preferred_language if session else None)
    auto_language = language_service.is_auto_language(requested_language)
    lang = language_service.resolve_language(student, requested_language)
    if auto_language:
        # 未指定语言时优先识别学生本次输入，其次按学生所在国家，最后保持中文
        detected = language_service.detect_language(original_content)
        if detected:
            lang = detected
        elif getattr(student, "abroad_country", None):
            lang = language_service.language_for_country(student.abroad_country)
    # 非中文输入先归一为中文，复用既有意图识别/情绪识别/工具与知识库逻辑
    content = language_service.normalize_input(original_content, lang)
    # 保留原始消息，只对明确纠正的查询去掉已否定的考务主题。
    content = re.sub(r"^不是(?:查)?(?:考试|考务)[，, ]+(?=(?:我是|我)?(?:想|要)?查(?:申请)?进度)", "", content)
    intent = classify_intent(content)
    tool = agent_tools_service.detect_tool(content)
    # 纯院校/国家知识查询（无情绪信号、非工具调用）直接走知识库检索，避免先输出情绪问候
    peer_help = policy.peer_emergency(content)
    emergency = policy.urgent(content) or peer_help
    resources = [policy.emergency(content)]
    if tool is None and intent == "emotion_chat" and not emergency and not _mood_signal(content):
        try:
            _info = knowledge_service.lookup(db, content, student)
        except Exception:  # noqa: BLE001
            _info = None
        if _info and (_info.get("schools") or _info.get("countries")):
            intent = "knowledge_query"

    if session is None:
        session = StudentChatSession(student_id=student.id, title=original_content[:30], last_intent=intent)
        db.add(session)
        db.flush()

    session.preferred_language = "auto" if auto_language else lang
    user_msg = StudentChatMessage(
        session_id=session.id, student_id=student.id, role="user", content=original_content, intent_code=intent
    )
    db.add(user_msg)
    db.flush()

    analysis = analyze_emotion(content, db=db)
    refund_level = refund_service.level(content)
    refund_turn = (refund_service.continuation(db, session, user_msg, content.strip())
                   if not refund_level and not emergency and not tool and intent in ("smalltalk", "emotion_chat", "upselling")
                   else None)
    if refund_turn:
        refund_level = {"declined": "normal", "reason": "medium"}.get(refund_turn, "high")
    if emergency and refund_level and analysis["risk_level"] != "high":
        # 先响应本轮求救，不把紧急求助当退款转接处理。
        refund_level = "normal"
    if refund_level and not emergency and intent not in ("handover_declined", "human_handover", "feedback_submit"):
        intent = "business_support"
    care = (analysis["risk_level"] == "high" or bool(analysis.get("is_crisis"))
            or (intent == "emotion_chat" and not tool and not emergency
                and _mood_signal(policy.risk_text(content))))
    if care:
        psych_service.add_record(db, student.id, content, analysis, source="chat",
                                 session_id=session.id, message_id=user_msg.id)
    try:
        high = psych_service.process_high_risk(db, student, content, analysis, operator_id=user.id,
                                               refund_level=refund_level, status_only=refund_turn == "status")
    except AuditError as exc:
        db.rollback()
        if analysis.get("risk_level") != "high" and not analysis.get("is_crisis"):
            if refund_level == "high":
                failed = _help_without_dispatch(session_id, lang, exc)
                failed["risk"].update(business_types=["refund"], refund_level="high")
                failed.update(intent="business_support", intent_label="退费诉求", resources=[], notice="")
                failed["reply"] = "退费诉求" + failed["reply"] + "本次未提交退款申请。"
                return failed
            raise
        return _help_without_dispatch(session_id, lang, exc, crisis=True)
    if care:
        psych_service.update_profile(db, student.id, analysis, force_high=analysis["risk_level"] == "high")
    else:
        # 沉默召回只依赖交互时间，不写入情绪记录或修改已有等级。
        psych_service.get_or_create_profile(db, student.id).last_interaction_time = now()

    reply_text: str
    data: dict[str, Any] = {}
    actions: list[dict[str, Any]] = []
    followup: str | None = None
    intent_label_override: str | None = None

    flow = _active_flow(db, student.id, session.id)
    command = content.strip(" 。！")
    # 已经在考务问答中时，“好的 / 不对”和“谢谢”有明确的流程含义。
    if flow and flow.flow_type == "academic_query" and intent == "smalltalk":
        if ((flow.stage == "confirm" and command in ("好的", "是的", "没错", "嗯", "对呀", "对啊", "不对", "不是"))
                or (flow.stage == "ask_more" and command == "谢谢")):
            intent = "academic_query"
    clauses = {part.strip() for part in re.split(r"[，,。；;！!\n]", content)}
    stop = bool(clauses & {"取消操作", "取消", "停止", "放弃", "放弃全部"})
    if flow and command in ("算了", "不用了", "取消并退出", "不感兴趣"):
        stop = True
    if flow and flow.flow_type == "custom_reminder" and re.fullmatch(
        r"(?:不用提醒了[，, ]*)?(?:取消吧|取消并退出|不用提醒了)|不取消[，, ]*保留原事项", command
    ):
        stop = True
    unsubscribe = bool(clauses & {"退订", "取消推荐", "不要营销", "停止推荐", "不再联系我"})
    unsubscribe = unsubscribe or policy.refuses_promotions(clauses)
    unsubscribe = unsubscribe or bool(re.fullmatch(r"请?(?:不要|别|不用)(?:再)?联系我了?", command))
    had_requests = bool(flow)
    queued = db.scalar(select(StudentChatFlow).where(
        StudentChatFlow.student_id == student.id, StudentChatFlow.session_id == session.id,
        StudentChatFlow.flow_type == "choose_request", StudentChatFlow.status == "queued",
    ).order_by(StudentChatFlow.id.desc()).limit(1).with_for_update().execution_options(populate_existing=True))
    if queued and (not queued.expires_at or queued.expires_at <= now()):
        _close_flow(db, queued, "expired")
        queued = None
    had_requests = had_requests or bool(queued)
    if queued and (high.get("triggered") or emergency or care or
                   intent == "human_handover" or stop or unsubscribe):
        _close_flow(db, queued, "cancelled")
        queued = None
    request_number = _request_number(command)
    resume = command in ("继续下一项", "继续剩余", "待办列表") or (
        request_number is not None and command.startswith("继续第") and command.endswith("项")
    )
    if resume and flow is None and queued:
        flow, queued = queued, None
        flow.status = "active"
        db.flush()

    # 明确的“新意图”应打断旧的槽位流程，避免用户切换话题后被困在旧流程中
    if flow and flow.flow_type == "upselling":
        if intent in ("emotion_chat","knowledge_query","life_interest","upselling") and not care and (
            re.search(r"本科|专科|硕士|博士|在读|已毕业|雅思|只看项目",content)
            or content.strip() in _country_names(db, student)
        ):
            intent = "upselling"
        elif not stop and not unsubscribe:
            _close_flow(db, flow, "superseded")
            flow = None
    if flow is not None:
        force_new = intent in ("human_handover", "referral", "leave_request", "feedback_submit",
                               "profile_info", "handover_declined", "fees_query", "study_integrity", "citation_help",
                               "admission_limits", "record_privacy", "support_status")
        if flow.flow_type != intent and intent in (
            "progress_query", "overseas_life", "upselling", "exam_apply", "custom_reminder", "life_interest"
        ):
            force_new = True
        if intent == "academic_query" and (
            flow.flow_type not in ("academic_query", "exam_apply")
            or any(k in content for k in ["查询", "查一下", "查查", "看看我的"])
        ):
            force_new = True
        # 明确的情绪信号应打断槽位流程，优先安抚与情绪追问
        if intent == "emotion_chat" and _mood_signal(content):
            force_new = True
        if force_new:
            _close_flow(db, flow, "superseded")
            flow = None

    mixed_query = (any(k in content.lower() for k in PROGRESS_KEYWORDS)
                   and any(k in content for k in ACADEMIC_KEYWORDS))
    if high.get("triggered"):
        if care and intent == "handover_declined":
            intent = "emotion_chat"
        if flow is not None:
            _close_flow(db, flow, "interrupted")
        reply_text = _high_risk_reply(analysis, high)
        if high.get("business_risks") == ["refund"] and not care and not emergency:
            intent = "business_support"
            handover = high.get("handover") or {}
            receipt = _handover_who(handover)
            if handover.get("status") != "accepted":
                if handover.get("dispatch_status") == "accepted":
                    receipt = "通知中心已受理，尚未确认送达或接单"
                elif handover.get("dispatch_status") == "simulation":
                    role = {"consultant": "顾问", "teacher": "老师", "manager": "负责人"}.get(
                        handover.get("target_role"), "工作人员")
                    receipt = f"已分配给{role}。当前为演示环境，未真实通知，请直接联系负责顾问"
            reply_text = f"退费诉求已登记，{receipt}。这一步不会提交退款申请。"
        data = {"handover": high.get("handover")}
        if care or emergency:
            reply_text += "\n" + resources[0]["desc"]
            data.update(suggestions=analysis["suggestions"], resources=resources)
        actions = []
    elif emergency:
        if flow is not None:
            _close_flow(db, flow, "interrupted")
        intent = "emergency"
        if peer_help:
            resources = [{"name": "当地紧急服务", "desc": (
                "对方现在安全吗？如有眼前危险，请立即联系对方所在地的当地紧急服务，不要等待在线回复。"
                "在确保自身安全的前提下陪伴对方，或请附近可信任的人到场。"
                "认真倾听，帮助对方尽快联系学校心理咨询中心或当地专业人员。"
            )}]
        reply_text = resources[0]["desc"]
        data = {"resources": resources, "peer_help": peer_help}
    elif unsubscribe:
        if flow is not None:
            _close_flow(db, flow, "cancelled")
        data = upsell_service.set_consent(db, user, student, consent=False)
        reply_text = "已停止升学营销联系。"
        intent = "unsubscribe"
    elif stop:
        _close_flow(db, flow, "cancelled")
        reply_text = ("已退出当前操作，没有新增或取消已登记的事项。" if had_requests
                      else "当前没有进行中的操作。如需停止已设置的提醒，请说“取消提醒”。")
        data = {"submitted": False, "had_requests": had_requests}
        intent = "cancel"
    elif refund_level and intent == "business_support" and not care:
        if refund_turn == "declined":
            reply_text = "好的，这次不转接，也没有提交退款申请。"
        elif refund_turn == "status":
            reply_text = "当前没有匹配的待跟进退费诉求。需要重新联系顾问时，请说“我要退费”。"
        elif refund_level == "medium":
            intro = ("谢谢你告诉我原因。" if refund_turn == "reason" else
                     "退费条件要结合合同条款和服务进度核实。方便说说为什么考虑退费吗？")
            reply_text = (intro + "需要我请顾问联系你吗？"
                          + ("回复“是的”或“确定”即可转接，也可以说“不用了”。"
                             if settings.memory_enabled and not policy.no_memory(original_content)
                             else "需要转接时，请说“我要退费”。"))
        else:
            reply_text = ("退费资格、金额及到账时间需核对合同约定和服务进度。"
                          "如需办理，请说“我要退费”。本次未转接，也未提交申请。")
        data = {"submitted": False}
    elif (intent == "emotion_chat" and not care and not tool and not flow and not queued
          and settings.memory_enabled and (choice := smalltalk.game_choice(db, session, user_msg, content))):
        intent, reply_text = "smalltalk", choice
    elif (not care and not tool and not flow and not queued and not emergency
          and intent in ("emotion_chat", "knowledge_query", "overseas_life", "smalltalk", "upselling")
          and re.search(r"留学圈|同学社区|帖子|发帖|发个帖|贴吧|(?:看看|推荐|浏览|打开|查看).*社区", content)):
        intent, intent_label_override = "forum_query", "留学圈"
        data, actions = {}, []
        if re.search(r"发(?:个|一篇|一条)?帖|发布|代发|帮我(?:写|发)|删帖|编辑帖", content):
            reply_text = "请到「留学圈」自行发布或管理帖子，发布前可以选择公开或仅自己可见。我不会代你发帖。"
        else:
            country = _detect_country(content, _country_names(db, student))
            recs = life_service.recommend_forum_posts(db, student, country=country, limit=3)
            if recs:
                data["forum_recommendations"] = recs
                reply_text = "以下是留学圈里的公开帖子，由同学分享，点标题就能查看。"
            else:
                reply_text = "暂时没找到相关公开帖，可以到「留学圈」换个地区或关键词看看。"
    elif intent == "smalltalk" and not care and not tool:
        # 不把寒暄当作当前报名、提醒或待选任务的输入，也不推进或取消流程。
        kind = smalltalk.topic(content)
        reply_text = smalltalk.reply(db, session, user_msg, content, kind,
                                     use_history=settings.memory_enabled)
    elif content.strip(" 。！") in ("我的提醒","查看我的提醒","我的报考","查看我的报考"):
        if flow:
            _close_flow(db,flow,"superseded")
        if "提醒" in content:
            items = academic_service.list_custom_reminders(db,user)
            reply_text = "\n".join(f"#{r['id']} {r['title']} {r['local_time']} {r['timezone']} {r['status_label']}" for r in items) or "暂无提醒。"
        else:
            items = academic_service.list_exam_applications(db,user)["items"]
            reply_text = "\n".join(f"#{r['id']} {r['exam_name']} {r['status_label']}（正式报名以考点为准）" for r in items) or "暂无报考登记。"
        data = {"items": items}
        intent = "academic_query"
    elif not flow and not queued and command in ("确定", "确认") and intent == "emotion_chat":
        reply_text = "当前没有待确认的操作。本次没有提交任何事项。"
        data = {"submitted": False}
        intent = "cancel"
    elif flow is None and command in ("确认设置", "确认取消"):
        reply_text = "当前没有待确认的提醒操作，本次未作更改。可以发送“我的提醒”核对。"
        data = {"submitted": False}
        intent = "custom_reminder"
    elif intent == "record_privacy":
        reply_text = "这里仅能查询学生本人的记录。请让对方登录自己的账号查询。"
    elif intent == "support_status":
        reply_text = dialogue_support.support_status(db, student.id)
    elif intent == "admission_limits":
        reply_text = ("不能保证签证结果。请核对签证主管部门的要求，以正式决定为准。" if "签证" in content else
                      "不能保证录取。单项语言成绩不能代表全部条件。请核对目标项目的要求，以院校正式决定为准。")
    elif intent == "handover_declined":
        reply_text = "好的，本次未发起人工转接。你可以继续在这里提问。"
        data = {"submitted": False}
    elif intent == "fees_query":
        reply_text = "打开「透明收费」查看本人账单和缴费记录。如有疑问，请向负责顾问核对。"
    elif intent == "study_integrity":
        reply_text = "我不能代写、代考或替你提交作业。可以一起拆解题目、讨论你拟的提纲，或用独立示例练习引用。请先核对课程的学术诚信要求。"
    elif intent == "citation_help":
        reply_text = "先确认课程指定的引用格式。选一篇读过的文章，分别练习直接引用和用自己的话转述，给两处都标上来源。再对照学校图书馆的示例，逐项核对作者、年份、页码和文末参考文献。"
    elif intent == "business_support":
        reply_text = "如需了解退费或学籍变更，请先核对合同和办理条件，再联系负责顾问确认材料和流程。本次没有提交申请。"
        data = {"submitted": False}
    elif policy.no_memory(original_content) and intent == "emotion_chat" and not care:
        reply_text = "这轮内容不会加入记忆或摘要。聊天记录仍会保留，已有记忆不会被删除。"
        data = {"memory_saved": False}
        intent = "memory_disabled"
        actions = []
    elif not settings.memory_enabled and (
        memory_service.extract_explicit_memories(content) or memory_service.is_recall_query(content)
    ):
        reply_text = "当前记忆功能已关闭，未保存或读取记忆。"
        data = {"memory_saved": False}
        intent = "memory_disabled"
        actions = []
    elif (explicit := memory_service.extract_explicit_memories(content)):
        kind, body = explicit[0]
        saved = None
        try:
            saved = memory_service.remember(
                db,
                student_id=student.id,
                kind=kind,
                content=body,
                source="user_explicit",
                source_message_id=user_msg.id,
            )
        except Exception:  # noqa: BLE001
            logger.exception("保存显式记忆失败")
        if saved is not None:
            reply_text = f"好的，我记住了：{body}。"
            data = {"memory_saved": True, "memory_id": saved.id, "memory_kind": kind}
        else:
            reply_text = "我收到了，但这次没有保存成功，请稍后再试。"
            data = {"memory_saved": False}
        intent = "memory_save"
        intent_label_override = "记忆保存"
        actions = []
    elif intent == "emotion_chat" and not care and re.search(
        r"我(?:没有|没想过|不打算)(?:自杀|自残|轻生|伤害自己)", content
    ):
        reply_text = ("听起来你最近有些累。" if "累" in content else "谢谢你告诉我。")
        reply_text += "你现在安全吗？如果愿意，可以说说最近发生了什么，也可以联系学校心理咨询中心。"
    elif memory_service.is_recall_query(content):
        reply_text = memory_service.recall_reply(db, student.id, session.id, content)
        intent = "memory_recall"
        intent_label_override = "记忆回顾"
        actions = []
    elif resume and (flow is None or flow.flow_type != "choose_request"):
        reply_text = "请先完成当前事项或放弃全部。" if flow else "本会话没有可继续的待办，请重新说明。"
        data = {"submitted": False}
        intent = "choose_request"
    elif flow is not None and flow.flow_type == "choose_request":
        options = (flow.slots or {}).get("requests", [])
        index = request_number or int(command == "继续下一项")
        if 1 <= index <= len(options):
            request_text = options[index - 1]
            intent = classify_intent(request_text)
            remaining = options[:index - 1] + options[index:]
            if remaining:
                flow.status = "queued"
                _update_flow(db, flow, slots={"requests": remaining})
                queued = flow
            else:
                _close_flow(db, flow)
            if intent == "exam_apply":
                res = _start_exam_apply(db, student, session.id, request_text)
            elif intent == "custom_reminder":
                res = _start_custom_reminder(db, student, session.id, request_text, user)
            else:
                res = {"reply": "事项已变化，请重新说明。"}
            reply_text = res["reply"]
            data = {**res.get("data", {}), "submitted": False}
            actions = res.get("actions", [])
        else:
            reply_text = "\n".join(f"{i}. {item}" for i,item in enumerate(options, 1))
            reply_text += "\n请回复要继续的编号，例如“继续第1项”，或回复“放弃”。"
            data = {"pending_requests": options, "submitted": False}
            intent = "choose_request"
    elif intent in ("exam_apply","custom_reminder") and re.search("，|,|然后|顺便|同时|并且|再帮我",content):
        parts = [p.strip() for p in re.split("，|,|然后|顺便|同时|并且|再帮我",content) if p.strip()]
        candidates = [(classify_intent(p),p) for p in parts]
        writes=[p for kind,p in candidates if kind in ("exam_apply","custom_reminder")]
        queries=[(kind,p) for kind,p in candidates if kind in ("academic_query","progress_query")]
        if len(writes)>1 or queries:
            if flow:
                _close_flow(db,flow,"superseded")
            read=[_progress_reply(db,student) if kind=="progress_query" else _academic_reply(db,student,p) for kind,p in queries]
            reply_text="".join(r["reply"]+"\n" for r in read)+"尚未提交操作。请单独发送要继续的事项，也可以放弃。"
            if writes:
                _close_flow(db, queued, "superseded")
                queued = None
                _new_flow(db, student.id, session.id, "choose_request", {"requests": writes}, "choose")
                labels = [f"{i}. {line}" for i, line in enumerate(writes, 1)]
                reply_text = "".join(r["reply"] + "\n" for r in read) + "\n".join(labels)
                reply_text += "\n尚未提交。请回复“继续第1项”等编号，仅预览所选事项，其余暂不办理。也可以回复“放弃”。"
            data={"queries":[r["data"] for r in read],"pending_requests":writes,"submitted":False}
        else:
            res = (_start_exam_apply(db,student,session.id,content) if intent=="exam_apply"
                   else _start_custom_reminder(db,student,session.id,content,user))
            reply_text,data,actions=res["reply"],res.get("data",{}),res.get("actions",[])
    elif mixed_query and intent in ("academic_query", "progress_query"):
        if flow is not None:
            _close_flow(db, flow, "superseded")
        parts = {"academic_query": _academic_reply(db, student, content),
                 "progress_query": _progress_reply(db, student)}
        data = {"queries": {key: part.get("data", {}) for key, part in parts.items()}}
        reply_text = "\n\n".join(part["reply"] for part in parts.values())
        actions = [action for part in parts.values() for action in part.get("actions", [])]
    elif tool and intent not in ("human_handover","custom_reminder","academic_query","exam_apply","progress_query") and not (flow and flow.flow_type == "custom_reminder"):
        follow_calc = agent_tools_service.continuation(content) if tool == "calc" else None
        if follow_calc:
            previous = db.scalar(select(StudentChatMessage).where(
                StudentChatMessage.student_id == student.id, StudentChatMessage.session_id == session.id,
                StudentChatMessage.id < user_msg.id,
            ).order_by(StudentChatMessage.id.desc()).limit(1))
            prior = (previous.content if previous and previous.role == "assistant"
                     and previous.intent_code == "agent_calc" else "")
            res = agent_tools_service.continue_calculation(prior, *follow_calc)
        else:
            res = agent_tools_service.handle(db, student, content, tool)
        reply_text = res["reply"]
        data = res.get("data", {})
        intent = "agent_" + tool
        intent_label_override = INTENT_LABELS.get(intent, "小工具")
        actions = []
    elif intent == "upselling" and flow is not None and flow.flow_type == "upselling":
        res = _upsell_reply(db, user, student, content, session.id, flow)
        reply_text, data, actions = res["reply"], res["data"], res["actions"]
    elif flow is not None and not any(k in content for k in CANCEL_FLOW_KEYWORDS):
        res = _handle_active_flow(db, user, student, flow, content)
        reply_text, data, actions = res["reply"], res.get("data", {}), res.get("actions", [])
        intent = FLOW_INTENTS.get(flow.flow_type, intent)
        intent_label_override = INTENT_LABELS.get(intent)
    elif flow is not None and any(k in content for k in CANCEL_FLOW_KEYWORDS):
        _close_flow(db, flow, "cancelled")
        reply_text = "好的，已取消当前操作。如果你需要查考务、申请考试、设置提醒或聊聊天，随时告诉我。"
    elif intent == "referral":
        res = _referral_reply()
        reply_text, data, actions = res["reply"], res["data"], res["actions"]
    elif intent == "leave_request":
        reply_text = "请通过机构的正式请假渠道提交，入口不明确时请联系顾问。本次未提交请假。"
        data = {"submitted": False}
    elif intent == "feedback_submit":
        res = complaint_service.submit_from_chat(
            db, student, content=content, session_id=session.id, message_id=user_msg.id,
        )
        reply_text, data, actions = res["reply"], res.get("data", {}), res.get("actions", [])
    elif intent == "profile_info":
        res = _profile_info_reply(db, user, student, content, message_id=user_msg.id)
        reply_text, data, actions = res["reply"], res.get("data", {}), res.get("actions", [])
    elif intent == "human_handover":
        try:
            handover = _pending_manual(db, student.id, content) or psych_service.open_handover(
                db, student, source_type="manual", reason="学生主动要求转接人工",
                detail=content[:500], operator_id=user.id,
            )
        except AuditError as exc:
            db.rollback()
            return _help_without_dispatch(session_id, lang, exc)
        reply_text = _handover_who(handover) + "。"
        data = {"handover": handover}
        actions = []
    elif intent == "academic_query":
        res = _start_academic_query(db, student, session.id, content)
        reply_text, data, actions = res["reply"], res.get("data", {}), res.get("actions", [])
    elif intent == "exam_apply":
        res = _start_exam_apply(db, student, session.id, content)
        reply_text, data, actions = res["reply"], res.get("data", {}), res.get("actions", [])
    elif intent == "custom_reminder":
        res = _start_custom_reminder(db, student, session.id, content, user)
        reply_text, data, actions = res["reply"], res.get("data", {}), res.get("actions", [])
    elif intent == "life_interest":
        res = _start_life_interest(db, student, session.id, content, user)
        reply_text, data, actions = res["reply"], res.get("data", {}), res.get("actions", [])
    elif intent == "progress_query":
        res = _progress_reply(db, student, content)
        reply_text, data, actions = res["reply"], res["data"], res["actions"]
    elif intent == "overseas_life":
        res = _life_reply(
            db,
            student,
            content,
            session_id=session.id,
            current_message_id=user_msg.id,
            language=lang,
        )
        reply_text, data, actions = res["reply"], res["data"], res["actions"]
    elif intent == "upselling":
        res = _upsell_reply(db, user, student, content, session.id)
        reply_text, data, actions = res["reply"], res["data"], res["actions"]
    elif intent == "knowledge_query":
        push = knowledge_service.build_push(db, student, content, intent)
        if push:
            reply_text = push["text"]
            data = {
                "knowledge_push": {
                    "sources": push.get("sources", []), "evidence": push.get("evidence"),
                    "countries": push.get("countries", []),
                    "schools": push.get("schools", []),
                    "policy_id": push.get("policy_id"),
                    "life_ids": push.get("life_ids", []),
                }
            }
        else:
            # 关键事实问题不让通用大模型自由发挥；其余问题走 DeepSeek 兜底
            ds_reply = None
            if not _is_fact_question(content):
                ds_reply = _deepseek_fallback(
                    db,
                    student,
                    content,
                    reason="knowledge_not_found",
                    session_id=session.id,
                    current_message_id=user_msg.id,
                    language=lang,
                )
            if ds_reply:
                reply_text = ds_reply["reply"]
                data = {"deepseek": ds_reply}
            else:
                gap = _record_knowledge_gap(db, student, content, session.id, "knowledge_not_found")
                reply_text = _gap_reply(gap)
                data = {"knowledge_gap_id": gap["id"]}
        actions = []
    else:
        # 情绪关怀 + 心理高危
        mood_signal = _mood_signal(content)
        ds_reply = None
        gap = None
        fact_handled = False
        if analysis["risk_level"] == "low" and not mood_signal and not high.get("triggered"):
            # 既不是情绪倾诉、也不属于系统已覆盖的业务/知识问题：
            # 关键事实问题转老师温柔确认，其余问题交给 DeepSeek-V4.1-Flash 回答
            if _is_fact_question(content):
                gap = _record_knowledge_gap(db, student, content, session.id, "unmatched_question")
                reply_text = _gap_reply(gap)
                data = {"knowledge_gap_id": gap["id"]}
                intent_label_override = "老师确认"
                fact_handled = True
            else:
                ds_reply = _deepseek_fallback(
                    db,
                    student,
                    content,
                    reason="unmatched_question",
                    session_id=session.id,
                    current_message_id=user_msg.id,
                    language=lang,
                )
        if fact_handled:
            pass
        elif ds_reply:
            reply_text = ds_reply["reply"]
            data = {"deepseek": ds_reply}
        else:
            if analysis["risk_level"] in ("high", "medium"):
                fallback = _high_risk_reply(analysis, high) if analysis["risk_level"] == "high" else (
                    "听起来你现在有些" + analysis["emotion_tag"] + "，谢谢你愿意说出来。"
                )
            elif "不太开心" in content:
                fallback = "听起来今天有些不顺心。愿意聊聊发生了什么吗？"
            elif any(k in content for k in ("压力很大", "压力太大", "睡不好")):
                fallback = ("听起来这段时间很辛苦。今晚可以先写下最担心的一件事，给明天留一个能完成的小目标。"
                            "如果压力或睡眠问题持续影响生活，建议联系学校心理咨询中心或校医。你愿意聊聊最困扰你的部分吗？")
            else:
                fallback = (
                    "我在听，也谢谢你和我说这些。"
                    + ("看到你状态不错，继续保持～" if analysis["emotion_tag"] in ("积极", "平稳") else "")
                    + "如果有什么具体困扰（比如考试、进度、想家），也可以直接问我；想和老师聊聊可以随时预约学校心理老师。"
                )
            if care:
                reply_text = fallback
            elif (intent == "emotion_chat" and not _is_fact_question(content)
                  and not re.search(r"谁|哪|为何|为什么|多少|几[个点时天月年]|什么|吗|怎么|如何|是否|能否|请问|帮我|查询|[?？]", content)):
                reply_text = "我在听，愿意再说说刚才的事吗？"
            else:
                reply_text = "暂时没有可核实的答案。请补充你想查询的具体事项，或选择转人工。"
            if analysis["risk_level"] == "high":
                reply_text = _high_risk_reply(analysis, high) + (
                    "\n\n请记住：AI 不能替代专业心理咨询或医疗诊断；如你有立即的生命危险，请拨打 110/120 或前往最近医院急诊。"
                )
            data = {
                "suggestions": analysis["suggestions"],
                "resources": PSYCH_RESOURCES,
            }
            # 负面情绪：先查最近成绩，再追问是否因成绩不理想；同时推送站内消息
            if care and not high.get("triggered"):
                followup = psych_service.build_mood_followup(db, student, analysis)
                if followup:
                    reply_text = reply_text.rstrip() + "\n\n" + followup
                    try:
                        psych_service.notify_emotion_care(db, student, followup)
                    except Exception:  # noqa: BLE001
                        logger.exception("notify emotion care failed")
                    data["emotion_followup"] = followup

    # 只有学生问题本身是在询问国家/院校/政策/生活知识时，才走 knowledge_query 分支返回知识库内容；
    # 其他意图（工具、考务、进度、情绪等）不再额外追加“知识库推送”，避免答非所问。

    page_view = {
        "academic_query": "academic",
        "exam_apply": "academic",
        "custom_reminder": "academic",
        "progress_query": "progress",
        "fees_query": "fees",
        "overseas_life": "life",
        "forum_query": "forum",
        "life_interest": "life",
        "upselling": "upsell",
        "referral": "upsell",
        "emotion_chat": "psych",
        "human_handover": "psych",
    }.get(intent)
    for action in actions:
        url = action.get("url") or ""
        if url.startswith("/qimei/student/"):
            action["url"] = "/qimei/?view=" + url.rsplit("/", 1)[-1]
    life_gap = intent == "overseas_life" and data.get("knowledge_gap_id")
    if intent == "fees_query" or life_gap or (intent == "upselling" and data.get("recommendations")) or _should_attach_link(intent, content, reply_text):
        if page_view:
            page_url = f"/qimei/?view={page_view}"
            if not any(a.get("url") == page_url for a in actions):
                actions.append({"type": "link", "label": "打开对应页面", "url": page_url})
            if page_url not in reply_text:
                reply_text = reply_text.rstrip() + f"\n\n🔗 对应页面：{page_url}"
    else:
        actions = [a for a in actions if not (a.get("type") == "link" and a.get("url"))]
    seen_urls: set[str] = set()
    unique_actions: list[dict[str, Any]] = []
    for action in actions:
        url = action.get("url")
        if action.get("type") == "link" and url:
            if url in seen_urls:
                continue
            seen_urls.add(url)
        unique_actions.append(action)
    actions = unique_actions

    # 直接返回自然语言回复（不再拼接 **答**/**依据**/**补充**/**来源** 四段模板）
    # 兜底大模型回复正文直接返回，不再追加大模型来源/时效提示语
    if care and high.get("triggered") and "不能替代" not in reply_text:
        reply_text = reply_text.rstrip() + (
            "\n\nAI 不能替代专业心理咨询或医疗诊断；如情况紧急，请直接拨打当地急救电话或心理援助热线。"
        )
    if queued:
        data["remaining_requests"] = len(queued.slots["requests"])
        if not _active_flow(db, student.id, session.id):
            reply_text += "\n还有未办理事项，回复“继续下一项”可预览，或回复“放弃全部”。"
    model_answer = bool(data.get("deepseek"))
    if not model_answer:
        reply_text = _soften_reply(reply_text)
    if not model_answer and intent not in ("progress_query", "support_status", "record_privacy") and not peer_help:
        reply_text = language_service.format_reply(reply_text, lang)
    reply_language = "zh"
    if not high.get("triggered") and not queued:
        reply_text, reply_language = language_service.local_result(intent, lang, data, reply_text)
        if model_answer:
            reply_language = lang if settings.memory_external_enabled and settings.memory_enabled else "zh"
    # 最终输出前统一翻译为学生所选语言，避免出现中文/英文/混合语言回复
    if (not model_answer and lang != "zh" and reply_language != lang and settings.translation_enabled
            and not (care or high.get("triggered") or emergency)
            and intent not in ("profile_info", "feedback_submit", "progress_query", "support_status",
                               "academic_query", "custom_reminder", "exam_apply", "fees_query", "record_privacy")):
        reply_text = language_service.translate_final_reply(reply_text, lang)
        reply_language = lang

    # 界面文案本地化（动作标签、提示、建议），失败时保留中文
    notice_text = AI_NOTICE
    suggestion_localized = [str(s) for s in analysis["suggestions"]]
    if lang != "zh":
        label_texts: list[str] = [str(a["label"]) for a in actions if a.get("label")]
        batch = label_texts + [AI_NOTICE] + suggestion_localized
        localized = _localize_texts(batch, lang)
        if len(localized) == len(batch):
            for action in actions:
                if action.get("label"):
                    action["label"] = localized.pop(0)
            notice_text = localized.pop(0)
            suggestion_localized = localized
        else:
            for action in actions:
                if action.get("label"):
                    action["label"] = language_service.localize_label(str(action["label"]), lang)
            notice_text = language_service.localize_label(AI_NOTICE, lang)
            suggestion_localized = [
                language_service.localize_label(str(s), lang) for s in suggestion_localized
            ]
    if isinstance(data, dict) and data.get("deepseek"):
        intent_label_override = "AI 助手"
    intent_label = intent_label_override or INTENT_LABELS.get(intent, intent)
    if lang != "zh":
        intent_label = language_service.localize_label(intent_label, lang)

    assistant_msg = StudentChatMessage(
        session_id=session.id, student_id=student.id, role="assistant", content=reply_text, intent_code=intent
    )
    memory_private = bool(refund_level is not None or care or emergency or high.get("triggered") or intent in (
        "human_handover", "handover_declined", "support_status", "record_privacy", "fees_query",
        "feedback_submit", "profile_info", "business_support",
        "progress_query", "academic_query", "custom_reminder", "exam_apply", "upselling", "life_interest"))
    user_msg.intent_code = intent
    if (settings.memory_enabled and not policy.no_memory(original_content)
            and not care and not emergency and intent == "business_support"):
        if refund_level == "medium" and not high.get("triggered"):
            assistant_msg.intent_code = "refund_prompt"
        elif refund_level == "high" and high.get("handover"):
            assistant_msg.intent_code = "refund_open"
    if memory_private or policy.no_memory(original_content) or not settings.memory_enabled or (
        isinstance(data, dict) and (data.get("pending_requests") or data.get("remaining_requests"))
    ):
        user_msg.memory_excluded = assistant_msg.memory_excluded = 1
    db.add(assistant_msg)
    session.last_intent = intent
    session.update_time = now()
    db.add(session)
    db.commit()
    db.refresh(assistant_msg)
    # 本轮提交后更新滚动摘要/显式记忆；失败只回滚本步骤，不影响已提交回复
    memory_service.after_turn(
        db,
        student_id=student.id,
        session_id=session.id,
        content=content,
        source_message_id=user_msg.id,
        allow_memory=not memory_private and intent not in ("memory_save", "smalltalk"),
        allow_summary=not memory_private and intent != "smalltalk",
    )

    # 心理支持类附加内容只在情绪关怀/转人工/高危场景返回，避免工具、学业、进度等回答被无关内容打扰
    show_support = care or emergency or intent == "human_handover"
    data.pop("suggestions", None)
    if not show_support:
        data.pop("resources", None)
    else:
        suggestion_localized = _unique_suggestions(reply_text, suggestion_localized)
        if not high.get("triggered") and not emergency:
            suggestion_localized = suggestion_localized[:2]
    return {
        "session_id": session.id,
        "message_id": assistant_msg.id,
        "intent": intent,
        "intent_label": intent_label,
        "language": lang, "reply_language": reply_language, "offline_intent_languages": ["zh","en","de","ja"],
        "reply": reply_text,
        "risk": {
            "triggered": bool(high.get("triggered")),
            "business_types": high.get("business_risks", []),
            **({"refund_level": refund_level} if refund_level else {}),
            "teacher_notified": bool(high.get("notified")),
            "handover": high.get("handover"),
        },
        "suggestions": suggestion_localized if show_support else [],
        "resources": resources if show_support else [],
        "notice": notice_text if show_support else "",
        "actions": actions,
        "data": data,
    }


def list_sessions(db: Session, user: AuthUser) -> list[dict[str, Any]]:
    if not user.is_student:
        raise ApiError("聊天记录仅本人可见", code=4001, http_status=403)
    student = require_own_student(db, user)
    rows = db.scalars(
        select(StudentChatSession)
        .where(StudentChatSession.student_id == student.id)
        .order_by(StudentChatSession.update_time.desc(), StudentChatSession.id.desc())
    ).all()
    return [
        {
            "id": s.id,
            "title": s.title,
            "last_intent": s.last_intent,
            "update_time": s.update_time.isoformat(sep=" ") if s.update_time else None,
            "create_time": s.create_time.isoformat(sep=" ") if s.create_time else None,
        }
        for s in rows
    ]


def get_messages(db: Session, user: AuthUser, session_id: int) -> dict[str, Any]:
    if not user.is_student:
        raise ApiError("聊天记录仅本人可见", code=4001, http_status=403)
    student = require_own_student(db, user)
    session = _owned_session(db, student.id, session_id)
    rows = db.scalars(
        select(StudentChatMessage)
        .where(StudentChatMessage.session_id == session_id, StudentChatMessage.student_id == student.id)
        .order_by(StudentChatMessage.id.asc())
    ).all()
    return {
        "session": {"id": session.id, "title": session.title, "last_intent": session.last_intent},
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "intent": m.intent_code,
                "create_time": m.create_time.isoformat(sep=" ") if m.create_time else None,
            }
            for m in rows
        ],
    }


def submit_feedback(
    db: Session,
    user: AuthUser,
    message_id: int,
    rating: int,
    comment: str | None = None,
) -> dict[str, Any]:
    """学生对助手回复的反馈（感觉有帮助 / 感觉没帮上）。"""
    if not user.is_student:
        raise ApiError("反馈仅限学生提交", code=4001, http_status=403)
    student = require_own_student(db, user)
    message = db.get(StudentChatMessage, message_id)
    if message is None or message.student_id != student.id:
        raise ApiError("消息不存在或无权访问", code=4001, http_status=404)
    _owned_session(db, student.id, message.session_id)
    if message.role != "assistant":
        raise ApiError("只能对助手回复提交反馈", code=4002, http_status=400)
    if rating not in (1, -1):
        raise ApiError("rating 仅支持 1 或 -1", code=4002, http_status=400)
    row = db.scalar(
        select(StudentChatFeedback).where(
            StudentChatFeedback.message_id == message_id,
            StudentChatFeedback.student_id == student.id,
        )
    )
    text = (comment or "").strip()[:500] or None
    if row is None:
        row = StudentChatFeedback(
            message_id=message_id, student_id=student.id, rating=rating, comment=text
        )
    else:
        row.rating = rating
        row.comment = text
        row.update_time = now()
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "message_id": row.message_id,
        "rating": row.rating,
        "comment": row.comment,
    }


def _student_name(db: Session, student_id: int) -> str:
    student = db.get(StudentInfo, student_id)
    if student is None:
        return "学生"
    sys_user = db.get(SysUser, student.user_id) if student.user_id else None
    return (sys_user.real_name or sys_user.username) if sys_user else "学生"


def list_knowledge_gaps(
    db: Session,
    status: str | None = None,
    student_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = select(StudentKnowledgeGap).order_by(StudentKnowledgeGap.create_time.desc(), StudentKnowledgeGap.id.desc())
    if status:
        stmt = stmt.where(StudentKnowledgeGap.status == status)
    if student_id:
        stmt = stmt.where(StudentKnowledgeGap.student_id == student_id)
    rows = db.scalars(stmt.limit(max(1, min(limit, 500)))).all()
    return [
        {
            "id": g.id,
            "student_id": g.student_id,
            "student_name": _student_name(db, g.student_id),
            "session_id": g.session_id,
            "question": g.question,
            "topic": g.topic,
            "status": g.status,
            "answer": g.answer,
            "handled_by": g.handled_by,
            "create_time": g.create_time.isoformat(sep=" ") if g.create_time else None,
            "update_time": g.update_time.isoformat(sep=" ") if g.update_time else None,
        }
        for g in rows
    ]


def answer_knowledge_gap(
    db: Session,
    gap_id: int,
    answer: str,
    handler: AuthUser,
) -> dict[str, Any]:
    gap = db.get(StudentKnowledgeGap, gap_id)
    if gap is None:
        raise ApiError("知识缺口记录不存在", code=4001, http_status=404)
    text = (answer or "").strip()
    if not text:
        raise ApiError("回复内容不能为空", code=4002, http_status=400)
    gap.answer = text
    gap.status = "answered"
    gap.handled_by = handler.id
    gap.update_time = now()
    student = db.get(StudentInfo, gap.student_id)
    notified = False
    if student and student.user_id:
        notification = notify_send(
            db,
            user_id=student.user_id,
            notification_type="knowledge_gap_answer",
            title="老师回复了你的问题",
            content="你的待确认问题有新回复，请登录查看。",
            target_url="/qimei/?view=chat",
            channels=["system"],
            related_type="student_knowledge_gap",
            related_id=gap.id,
        )
        notified = notification.get("send_status") == "sent"
    db.add(gap)
    db.commit()
    db.refresh(gap)
    return {
        "id": gap.id,
        "status": gap.status,
        "answer": gap.answer,
        "notified": notified,
    }


def list_chat_feedback(
    db: Session,
    rating: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = select(StudentChatFeedback).order_by(StudentChatFeedback.create_time.desc(), StudentChatFeedback.id.desc())
    if rating is not None:
        stmt = stmt.where(StudentChatFeedback.rating == rating)
    rows = db.scalars(stmt.limit(max(1, min(limit, 500)))).all()
    result: list[dict[str, Any]] = []
    for row in rows:
        message = db.get(StudentChatMessage, row.message_id)
        result.append(
            {
                "id": row.id,
                "message_id": row.message_id,
                "student_id": row.student_id,
                "student_name": _student_name(db, row.student_id),
                "rating": row.rating,
                "comment": row.comment,
                "reply": (message.content[:500] if message else ""),
                "intent": message.intent_code if message else None,
                "create_time": row.create_time.isoformat(sep=" ") if row.create_time else None,
            }
        )
    return result
