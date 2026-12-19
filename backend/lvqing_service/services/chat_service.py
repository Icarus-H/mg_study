"""M2-04/05/06/09/10/11/14 客服对话编排：意图路由、知识问答、推荐、活动报名、闲聊人设、转人工、降级兜底。"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import AppError
from ..models import ChatMessage, ChatSession, LvqingChatSessionChannel
from ..utils import mask_text, now_shanghai
from .event_service import EventService, phone_or_email
from .customer_service_dify import CustomerDifyError, CustomerServiceDify
from .external import ExternalClients
from .handoff_service import HandoffService
from .intent_service import CUSTOMER_INTENTS, classify
from .knowledge_service import KnowledgeService
from .llm_service import LlmService
from .recommend_service import recommend
from .slot_service import clarify_question, extract_slots, missing_for_event

logger = logging.getLogger("lvqing.chat")


def _strip_think_blocks(text: str) -> str:
    """Remove model reasoning blocks before replies are stored or returned."""
    cleaned = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", text or "", flags=re.I | re.S)
    return re.sub(r"</?think\b[^>]*>", "", cleaned, flags=re.I).strip()


FOLLOW_UP_INTENTS = {
    "company_inquiry",
    "business_query",
    "policy_query",
    "course_recommend",
    "event_register",
    "faq",
    "casual_chat",
}


def _pending_secondary_intents(classification: Dict[str, Any], primary: str) -> List[Dict[str, str]]:
    labels = {
        item["intent"]: item["label"] for item in classification.get("intents", [])
    }
    return [
        {"intent": code, "label": labels.get(code, code), "status": "awaiting_confirmation"}
        for code in classification.get("intent_codes", [])
        if code in FOLLOW_UP_INTENTS and code != primary
    ]

CRISIS_REPLY = (
    "很抱歉听到您现在这么难受。您并不孤单，有人愿意听您说。\n"
    "全国 24 小时心理援助热线：400-161-9995；北京心理危机研究与干预中心：010-82951332。\n"
    "如果您有伤害自己的念头，请立即拨打 120 或前往就近医院急诊，也可以马上告诉身边信任的人。\n"
    "我这边也会提醒人工顾问尽快联系您。"
)
SENSITIVE_REPLY = (
    "抱歉，这类内容我无法协助。我们可以聊留学规划、院校专业、签证政策、活动报名或课程项目等合规问题。"
)
PERSONA_SYSTEM = (
    "你叫吕青，是广东教育服务有限公司的年轻化 AI 顾问，语气亲切、活泼、可爱，符合年轻人的交流习惯，"
    "可以适度使用网络用语和轻松表达，但回答要简短（不超过 80 字）。"
    "红线：不索取隐私、不引导线下单独见面、不承诺录取/签证/退费、不讨论违法违规内容。"
    "如果用户表达情绪危机，要建议其联系人工顾问并告知心理援助热线。"
)
CASUAL_REPLIES = [
    "哈喽～我是吕青，留学路上有啥想了解的都可以问我呀 😊",
    "收到啦～今天也要元气满满！有留学规划、课程项目或活动的问题随时找我～",
    "哈哈，好呀～不过我更擅长留学咨询和活动报名，要不要我帮你推荐个项目？",
    "谢谢你的关注～我会一直在线帮你解答留学相关问题，人工顾问非在线时段也可以先给我留言哦。",
]
PROFILE_QUESTIONS = {
    "education": "为了帮您筛选合适项目，方便说一下您目前的学历吗？（如高中、本科；也可以跳过）",
    "country": "您目前更想去哪个国家或地区？（如新加坡、德国；也可以跳过）",
    "major": "您想申请或学习什么专业方向？（也可以跳过）",
    "timeline": "您大概计划什么时候开始申请或入学？（也可以跳过）",
    "budget": "您对留学预算有没有大致范围？（也可以跳过）",
}
PROFILE_SKIP_RE = re.compile(r"^(不想说|不方便说|暂时不说|先不说|跳过|不确定|不知道|暂时没有|没有想好)[。！!，, ]*$")
PROFILE_TRIGGER_RE = re.compile(r"(想留学|想出国|准备留学|打算留学|计划留学|想申请|准备申请|打算申请|留学规划|升学规划)")
PROFILE_STUDY_RE = re.compile(r"(留学|出国|升学|读研|读本科|硕士申请|本科申请|院校申请|申请条件|项目推荐)")
PROFILE_NEW_QUESTION_RE = re.compile(r"[?？]|(请问|怎么|如何|哪些|什么|介绍|推荐|条件|要求|政策|材料|费用|学费|流程|报名|服务)")
PROFILE_CONFIRM_RE = re.compile(r"^(确认|确认保存|保存|同意保存|确认并保存)[。！! ]*$")
PROFILE_DECLINE_RE = re.compile(r"^(不保存|暂不保存|取消保存|不同意|不用保存)[。！! ]*$")
PROFILE_EDIT_RE = re.compile(r"^(修改|改|更正|更新|调整|补充)(一下|资料|信息)?")
PERSONA_UNSAFE_PATTERNS = (
    re.compile(r"(?:(?:保证|承诺|确保|包办).{0,10}(?:录取|签证|退费|退款)|包录取|保签证)"),
    re.compile(r"(?:私下|单独).{0,8}(?:见面|约会)"),
    re.compile(r"(?:身份证|银行卡|验证码|密码).{0,10}(?:发给|告诉|提供|给我)"),
    re.compile(r"(?:怎么|教你|帮你).{0,12}(?:造假|代考|假材料|赌博|毒品)"),
)
MENU_REPLY = (
    "我可能没太理解您的意思～您可以试试问我：\n"
    "· 公司信息 / 业务范围 / 留学政策（如“新加坡本科申请要求”）\n"
    "· 课程与项目推荐（告诉我学历、意向国家、专业、预算和时间线）\n"
    "· 近期活动与报名\n"
    "· 常见问题（费用、退费、流程、材料等）"
)


def _now_iso() -> str:
    return now_shanghai().isoformat(timespec="seconds")


def _persona_reply_is_safe(content: str) -> bool:
    return not any(pattern.search(content or "") for pattern in PERSONA_UNSAFE_PATTERNS)


class ChatService:
    def __init__(
        self,
        settings: Settings,
        llm: LlmService,
        knowledge: KnowledgeService,
        event: EventService,
        handoff: HandoffService,
        external: ExternalClients,
        customer_dify: Optional[CustomerServiceDify] = None,
    ):
        self.settings = settings
        self.llm = llm
        self.knowledge = knowledge
        self.event = event
        self.handoff = handoff
        self.external = external
        self.customer_dify = customer_dify
        self._lock = threading.RLock()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._casual_seq = 0

    # ---------------- 会话状态 ----------------
    def _get_state(
        self, db: Session, session_id: str, user_id: Optional[int], channel: str
    ) -> Dict[str, Any]:
        with self._lock:
            state = self._sessions.get(session_id)
            if state is None:
                persisted_channel = (
                    db.query(LvqingChatSessionChannel)
                    .filter(LvqingChatSessionChannel.session_id == session_id)
                    .first()
                )
                source_channel = (
                    persisted_channel.source_channel if persisted_channel else channel
                )
                state = {
                    "session_id": session_id,
                    "user_id": user_id,
                    "source_channel": source_channel,
                    "last_channel": channel,
                    "history": [],
                    "slots": {},
                    "context": {},
                    "clarify_count": 0,
                    "not_found_count": 0,
                    "pending_event": None,
                    "pending_handoff": None,
                    "last_registration_id": None,
                    "lead_created": False,
                    "lead_id": None,
                    "created_at": _now_iso(),
                }
                self._sessions[session_id] = state
            elif user_id is not None:
                state["user_id"] = user_id
            state["last_channel"] = channel
            state["channel_record_needs_update"] = True
            return state

    def get_history(self, session_id: str, limit: int = 30) -> List[Dict[str, str]]:
        with self._lock:
            state = self._sessions.get(session_id)
            if not state:
                return []
            return list(state["history"][-limit:])

    def reset_session(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(session_id, None) is not None

    @staticmethod
    def _push_history(state: Dict[str, Any], role: str, content: str):
        # 联系方式等敏感信息不进内存上下文，也不下发给前端
        state["history"].append({"role": role, "content": mask_text(content)})
        if len(state["history"]) > 30:
            state["history"] = state["history"][-30:]

    # ---------------- 持久化（尽力而为） ----------------
    def _persist(
        self,
        db: Session,
        state: Dict[str, Any],
        user_text: str,
        reply: str,
        intent_code: str,
        tokens: int,
        elapsed_ms: int,
    ):
        try:
            now = now_shanghai()
            sess = (
                db.query(ChatSession)
                .filter(ChatSession.session_id == state["session_id"])
                .first()
            )
            if sess is None:
                sess = ChatSession(
                    session_id=state["session_id"],
                    user_id=state.get("user_id"),
                    status="active",
                    create_time=now,
                )
                db.add(sess)
            sess.user_id = state.get("user_id")
            sess.visitor_name = state["slots"].get("name") or sess.visitor_name
            sess.visitor_contact = state["slots"].get("contact") or sess.visitor_contact
            sess.last_message_time = now
            channel_record = (
                db.query(LvqingChatSessionChannel)
                .filter(LvqingChatSessionChannel.session_id == state["session_id"])
                .first()
            )
            if channel_record is None:
                channel_record = LvqingChatSessionChannel(
                    session_id=state["session_id"],
                    source_channel=state.get("source_channel") or "web",
                    last_channel=state.get("last_channel") or "web",
                )
                db.add(channel_record)
            else:
                channel_record.last_channel = state.get("last_channel") or "web"
            db.add(
                ChatMessage(
                    session_id=state["session_id"],
                    role="user",
                    content=mask_text(user_text),
                    intent_code=intent_code,
                    response_time_ms=elapsed_ms,
                )
            )
            db.add(
                ChatMessage(
                    session_id=state["session_id"],
                    role="assistant",
                    content=mask_text(reply),
                    intent_code=intent_code,
                    tokens_used=tokens,
                    response_time_ms=elapsed_ms,
                )
            )
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning("会话持久化失败（不影响回复）：%s", exc)

    # ---------------- 文案辅助 ----------------
    def _citations_text(self, citations: List[Dict[str, Any]]) -> str:
        if not citations:
            return ""
        lines = ["\n参考来源："]
        for i, c in enumerate(citations[:3], start=1):
            details = []
            source_file = c.get("source_file")
            if source_file and source_file != c.get("title"):
                details.append(str(source_file))
            if c.get("version"):
                details.append(f"版本 {c['version']}")
            effective_date = c.get("effective_date")
            updated_at = c.get("updated_at")
            if effective_date:
                details.append(f"生效日期 {effective_date}")
            elif updated_at:
                details.append(f"更新于 {updated_at}")
            suffix = f"（{'，'.join(details)}）" if details else ""
            lines.append(f"[{i}] {c.get('title') or '知识库资料'}{suffix}")
        return "\n".join(lines)

    def _persona_reply(self, db: Session, state: Dict[str, Any], message: str) -> Dict[str, Any]:
        """闲聊：模型可用时走模型 + 年轻化人设提示词；否则用规则话术兜底。"""
        if self.customer_dify is not None:
            try:
                context = state.setdefault("context", {})
                result = self.customer_dify.invoke(
                    message,
                    session_id=state["session_id"],
                    conversation_id=context.get("dify_conversation_id"),
                )
                if result.get("conversation_id"):
                    context["dify_conversation_id"] = result["conversation_id"]
                if result.get("reply") and _persona_reply_is_safe(result["reply"]):
                    return {"content": mask_text(result["reply"][:400]), "tokens": 0, "from_llm": True}
                logger.warning("Dify casual reply triggered safety rules; using local persona")
            except CustomerDifyError as exc:
                logger.warning("Dify casual route unavailable; using local persona: %s", exc)
        if self.llm.is_available(db):
            messages = [{"role": "system", "content": PERSONA_SYSTEM}]
            for h in state["history"][-6:]:
                messages.append({"role": h["role"], "content": h["content"][:400]})
            res = self.llm.invoke(db, "chat", messages)
            content = (res.get("content") or "").strip()
            if content and not res.get("degraded") and _persona_reply_is_safe(content):
                return {
                    "content": mask_text(content[:400]),
                    "tokens": int(res.get("prompt_tokens") or 0)
                    + int(res.get("completion_tokens") or 0),
                    "from_llm": True,
                }
            if content and not _persona_reply_is_safe(content):
                logger.warning("闲聊模型回复触发安全规则，改用固定话术")
            tokens = int(res.get("prompt_tokens") or 0) + int(res.get("completion_tokens") or 0)
        else:
            tokens = 0
        self._casual_seq += 1
        idx = (self._casual_seq + len(message)) % len(CASUAL_REPLIES)
        return {"content": mask_text(CASUAL_REPLIES[idx]), "tokens": tokens, "from_llm": False}

    @staticmethod
    def _next_profile_question(
        state: Dict[str, Any], assessment: Optional[Dict[str, Any]] = None
    ) -> str:
        slots = state.get("slots", {})
        skipped = set(state.get("context", {}).get("profile_skipped", []))
        engine_questions: Dict[str, str] = {}
        for product in (assessment or {}).get("products", []):
            for item in product.get("next_questions", []):
                if isinstance(item, dict) and item.get("field_key") and item.get("question"):
                    engine_questions[str(item["field_key"])] = str(item["question"])
        aliases = {"intended_country": "country", "intended_major": "major"}
        for field in PROFILE_QUESTIONS:
            if not slots.get(field) and field not in skipped:
                state.setdefault("context", {})["pending_profile_field"] = field
                for engine_field, question in engine_questions.items():
                    if aliases.get(engine_field, engine_field) == field:
                        return question
                return PROFILE_QUESTIONS[field]
        state.setdefault("context", {}).pop("pending_profile_field", None)
        return ""

    def _evaluate_profile(self, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        slots = state.get("slots", {})
        fields = {
            key: slots[source]
            for key, source in {
                "education": "education",
                "intended_country": "country",
                "intended_major": "major",
                "timeline": "timeline",
                "budget": "budget",
            }.items()
            if slots.get(source) not in (None, "")
        }
        if not fields:
            return None
        return self.external.profile_evaluate(fields)

    @staticmethod
    def _profile_fields_for_save(state: Dict[str, Any]) -> Dict[str, Any]:
        slots = state.get("slots", {})
        return {
            key: slots[source]
            for key, source in {
                "学历": "education",
                "意向国家": "country",
                "意向专业": "major",
                "计划时间": "timeline",
                "留学预算": "budget",
            }.items()
            if slots.get(source) not in (None, "")
        }

    def _profile_confirmation_prompt(
        self, state: Dict[str, Any], revised: bool = False
    ) -> str:
        fields = self._profile_fields_for_save(state)
        if not fields:
            return ""
        context = state.setdefault("context", {})
        context["pending_profile_confirmation"] = True
        context["pending_profile_snapshot"] = dict(fields)
        summary = "；".join(f"{name}：{value}" for name, value in fields.items())
        intro = "资料已按您的修改更新。当前摘要" if revised else "我整理了您刚才提供的资料"
        return (
            f"{intro}：{summary}。是否确认保存到留学服务画像中，"
            "用于后续咨询和项目研判？请回复“确认保存”或“不保存”。"
        )

    @staticmethod
    def _profile_answer_only(message: str) -> bool:
        """只有简短画像回答时才直接接收；含新问题则继续正常路由。"""
        return len(message) <= 30 and not PROFILE_NEW_QUESTION_RE.search(message)

    # ---------------- 转人工/留资 ----------------
    def _make_handoff(
        self,
        state: Dict[str, Any],
        intent: str,
        extra: str = "",
        priority: str = "normal",
        source: str = "customer_agent",
    ) -> Dict[str, Any]:
        summary = self.handoff.build_summary(
            state["history"],
            [intent] if intent else [],
            state["slots"],
            extra=extra,
        )
        res = self.handoff.create_ticket(
            session_id=state["session_id"],
            user_id=state.get("user_id"),
            summary=summary,
            intent=intent,
            slots=state["slots"],
            contact=state["slots"].get("contact"),
            name=state["slots"].get("name"),
            priority=priority,
            source=state.get("source_channel") or source,
            extra=extra,
        )
        if res.get("lead_id"):
            state["lead_created"] = True
            state["lead_id"] = res.get("lead_id")
        return res

    def _handoff_public(self, res: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "ticket_id": res.get("ticket_id"),
            "status": res.get("status"),
            "online": res.get("online"),
            "hours": res.get("hours"),
            "consultant": res.get("consultant"),
            "lead_id": res.get("lead_id"),
            "message": res.get("message"),
        }

    # ---------------- 活动匹配 ----------------
    @staticmethod
    def _event_score(name: str, text: str) -> int:
        text = (text or "").lower()
        name = (name or "").lower()
        if not text or not name:
            return 0
        if name in text:
            return 10
        clean = re.sub(r"[^\u4e00-\u9fa5a-z0-9]", "", name)
        grams = {clean[i : i + 2] for i in range(max(0, len(clean) - 1))}
        return sum(1 for g in grams if g in text)

    def _event_text(self, ev: Dict[str, Any]) -> str:
        parts = [str(ev.get("event_name") or "活动")]
        if ev.get("start_time"):
            parts.append(f"时间：{ev['start_time']}")
        if ev.get("location"):
            parts.append(f"地点/形式：{ev['location']}")
        if ev.get("event_type"):
            parts.append(f"形式：{ev['event_type']}")
        if ev.get("remaining") is not None:
            parts.append(f"剩余名额：{ev['remaining']}")
        return "，".join(parts)

    def _event_list_text(self, events: List[Dict[str, Any]]) -> str:
        lines = []
        for i, ev in enumerate(events[:5], start=1):
            lines.append(f"{i}. {self._event_text(ev)}")
        return "\n".join(lines)

    def _select_event(
        self, events: List[Dict[str, Any]], message: str, state: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        pending = state.get("pending_event") or {}
        pending_id = pending.get("event_id")
        # 明确点名优先
        scored = sorted(
            ((self._event_score(ev.get("event_name", ""), message), ev) for ev in events),
            key=lambda x: x[0],
            reverse=True,
        )
        if scored and scored[0][0] > 0:
            return scored[0][1]
        # 序号选择
        m = re.search(r"第?\s*([1-9])\s*(?:个|场|号)?", message)
        if m and not pending_id:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(events):
                return events[idx]
        if pending_id:
            for ev in events:
                if ev.get("id") == pending_id:
                    return ev
        if len(events) == 1:
            return events[0]
        return None

    def _handle_event(
        self,
        db: Session,
        state: Dict[str, Any],
        message: str,
        primary: str,
    ) -> Dict[str, Any]:
        text = message or ""
        slots = state["slots"]

        # 取消报名
        if ("取消" in text or "退掉" in text or "不去了" in text) and (
            "报名" in text or "活动" in text or "名额" in text or primary == "event_register"
        ):
            reg_id = state.get("last_registration_id")
            audit = self.external.audit_check(
                "M2_event",
                "db_write",
                "event_registration",
                {
                    "action": "cancel",
                    "registration_id": reg_id,
                    "session_id": state.get("session_id"),
                    "contact": mask_text(str(slots.get("contact") or "")),
                },
                operator_id=int(state.get("user_id") or 0),
            )
            if audit.get("audit_status") != "approved":
                return {
                    "reply": "取消报名属于写操作，需要人工确认后再处理。已记录您的请求，请稍后联系顾问。",
                    "handoff": None,
                }
            try:
                if reg_id:
                    res = self.event.cancel(db, int(reg_id), user_id=state.get("user_id"))
                elif slots.get("contact"):
                    mine = self.event.my_registrations(
                        db, user_id=state.get("user_id"), contact_info=slots.get("contact")
                    )
                    active = [r for r in mine if r.get("status") in ("registered", "attended")]
                    if not active:
                        return {"reply": "没有找到您可取消的报名记录。请确认是否已报名，或留下报名时的手机号/邮箱。", "handoff": None}
                    res = self.event.cancel(db, int(active[0]["id"]), user_id=state.get("user_id"), contact_info=slots.get("contact"))
                else:
                    return {"reply": "请提供报名时使用的手机号或邮箱，我帮您核对并取消报名。", "handoff": None}
                state["last_registration_id"] = None
                return {"reply": res.get("message", "报名已取消。"), "handoff": None}
            except AppError as exc:
                return {"reply": exc.message, "handoff": None}

        events = self.event.list_events(db)
        if not events:
            state["pending_event"] = None
            return {"reply": "近期暂时没有可报名的线上/线下活动，您可以留下联系方式，有新的讲座或说明会时我通知您。", "handoff": None}

        chosen = self._select_event(events, text, state)
        if chosen is None:
            state["pending_event"] = {
                "event_id": None,
                "event_ids": [ev["id"] for ev in events[:5]],
                "step": "choose",
            }
            return {
                "reply": "近期有以下活动可以报名：\n" + self._event_list_text(events) + "\n请告诉我您想参加哪一场（可说活动名称或序号）。",
                "handoff": None,
            }

        missing = missing_for_event(slots)
        if missing:
            state["pending_event"] = {"event_id": chosen["id"], "step": "collect"}
            labels = {"name": "您的姓名", "contact": "您的手机号或邮箱"}
            ask = "、".join(labels[m] for m in missing)
            return {
                "reply": f"好的，为您报名「{chosen['event_name']}」。请再告诉我{ask}，方便确认名额。",
                "handoff": None,
            }

        # AI 触发的写库必须经独立审计 LLM 通过（未联调时走 Mock）
        audit = self.external.audit_check(
            "M2_event",
            "db_write",
            "event_registration",
            {
                "action": "register",
                "event_id": int(chosen["id"]),
                "customer_name": str(slots.get("name") or ""),
                "contact_info": mask_text(str(slots.get("contact") or "")),
                "session_id": state.get("session_id"),
            },
            operator_id=int(state.get("user_id") or 0),
        )
        if audit.get("audit_status") != "approved":
            return {
                "reply": "报名信息需要人工确认后再提交，本次未直接写入系统。请稍后重试或留下联系方式让顾问联系您。",
                "handoff": None,
            }
        try:
            res = self.event.register(
                db,
                event_id=int(chosen["id"]),
                customer_name=str(slots.get("name") or ""),
                contact_info=str(slots.get("contact") or ""),
                user_id=state.get("user_id"),
            )
        except AppError as exc:
            state["pending_event"] = None
            return {"reply": exc.message, "handoff": None}

        state["pending_event"] = None
        if res.get("status") == "registered":
            reg = res.get("registration") or {}
            state["last_registration_id"] = reg.get("id")
            ev = res.get("event") or chosen
            notice = "确认通知已发送。" if res.get("notified") else "请凭报名姓名与联系方式准时参加。"
            reply = f"{res.get('message', '报名成功！')}\n活动：{ev.get('event_name')}；{self._event_text(ev)}。{notice}"
            if not state.get("user_id"):
                reply += "（登录后可接收系统通知）"
            return {"reply": reply, "handoff": None}
        return {"reply": res.get("message", "已为您加入候补。"), "handoff": None}

    # ---------------- 课程推荐 ----------------
    def _handle_recommend(self, db: Session, state: Dict[str, Any], query: str) -> Dict[str, Any]:
        res = recommend(db, state["slots"], top_k=3)
        if res.get("need_more_info"):
            state.setdefault("context", {})["profile_capture_active"] = True
            missing = res.get("missing") or []
            skipped = set(state["context"].get("profile_skipped", []))
            if any(field in skipped for field in missing):
                return {
                    "reply": "您选择跳过了精准推荐所需的信息，我暂时无法筛选匹配项目。您可以继续问公开的留学或项目问题，之后也可以随时补充该信息。",
                    "handoff": None,
                    "clarify": False,
                    "recommendations": [],
                }
            question = next(
                (PROFILE_QUESTIONS[field] for field in missing if field in PROFILE_QUESTIONS),
                "为了继续筛选项目，您方便补充一下目前的升学情况吗？（也可以跳过）",
            )
            state.setdefault("context", {})["pending_profile_field"] = next(
                (field for field in missing if field in PROFILE_QUESTIONS), None
            )
            state["clarify_count"] += 1
            if state["clarify_count"] > self.settings.max_clarify_rounds:
                state["clarify_count"] = 0
                h = self._make_handoff(state, "course_recommend", extra="多次追问后仍缺关键信息", priority="normal")
                state["pending_handoff"] = {"ticket_id": h["ticket_id"], "attempts": 0, "intent": "course_recommend"}
                return {
                    "reply": "为了不反复追问，我先为您转接人工顾问进一步了解情况，您也可以直接留下手机号或邮箱。\n" + h.get("message", ""),
                    "handoff": self._handoff_public(h),
                }
            return {
                "reply": question,
                "handoff": None,
                "clarify": True,
            }

        recs = res.get("recommendations") or []
        state["clarify_count"] = 0
        if not recs:
            return {
                "reply": res.get("summary") or "目前暂未找到完全匹配的项目，您可以考虑其他国家或方向，或转人工顾问进一步评估。",
                "handoff": None,
                "recommendations": [],
            }
        lines = [res.get("summary") or "为您筛选出以下较匹配的项目："]
        for i, r in enumerate(recs, start=1):
            price = f"{int(r['price']):,} 元" if r.get("price") is not None else "价格待咨询"
            lines.append(
                f"{i}. {r['project_name']}（{r.get('category') or '—'}，{price}，周期 {r.get('duration') or '以咨询为准'}）"
            )
            lines.append("   推荐理由：" + "；".join((r.get("reasons") or [])[:3]))
            if r.get("risks"):
                lines.append("   需注意：" + "；".join(r["risks"][:2]))
        if recs:
            state["context"]["last_project"] = recs[0]["project_name"]
            state["context"]["last_topic"] = recs[0]["project_name"]
        lines.append(res.get("disclaimer") or "")
        if res.get("lead_prompt"):
            lines.append(res["lead_prompt"])
        reply = "\n".join([x for x in lines if x])
        state["not_found_count"] = 0
        return {"reply": reply, "handoff": None, "recommendations": recs}

    # ---------------- 知识问答 ----------------
    def _handle_knowledge(self, db: Session, state: Dict[str, Any], query: str, intent: str) -> Dict[str, Any]:
        if self.customer_dify is not None:
            try:
                context = state.setdefault("context", {})
                result = self.customer_dify.invoke(
                    query,
                    session_id=state["session_id"],
                    conversation_id=context.get("dify_conversation_id"),
                )
                if result.get("conversation_id"):
                    context["dify_conversation_id"] = result["conversation_id"]
                citations = result.get("citations") or []
                if citations:
                    state["context"]["last_topic"] = citations[0].get("title")
                    state["context"]["last_project"] = citations[0].get("title")
                state["not_found_count"] = 0
                state["clarify_count"] = 0
                return {
                    "reply": result["reply"] + self._citations_text(citations),
                    "handoff": None,
                    "citations": citations,
                }
            except CustomerDifyError as exc:
                # Workflow errors fall back to the existing local retrieval path;
                # model fallback remains configured in Dify.
                logger.warning("Dify customer workflow unavailable; using local RAG: %s", exc)

        res = self.knowledge.answer(db, query)
        citations = res.get("citations") or [] if res.get("found") else []
        if res.get("found"):
            reply = (res.get("answer") or "").strip() + self._citations_text(citations)
            if citations:
                top = citations[0]
                state["context"]["last_topic"] = top.get("title")
                state["context"]["last_project"] = top.get("title")
            state["not_found_count"] = 0
            state["clarify_count"] = 0
            return {"reply": reply, "handoff": None, "citations": citations}

        state["not_found_count"] += 1
        if state["not_found_count"] >= 2:
            state["not_found_count"] = 0
            h = self._make_handoff(state, intent, extra="知识库未检索到可回答内容", priority="normal")
            state["pending_handoff"] = {"ticket_id": h["ticket_id"], "attempts": 0, "intent": intent}
            return {
                "reply": "抱歉，知识库中暂未找到与该问题直接相关的信息，我可以为您转接人工顾问进一步确认。您也可以直接留下手机号或邮箱。\n"
                + h.get("message", ""),
                "handoff": self._handoff_public(h),
                "citations": [],
            }
        return {
            "reply": res.get("answer") or "抱歉，知识库中暂未找到与该问题直接相关的信息。您可以换个说法，或转人工顾问咨询。",
            "handoff": None,
            "citations": [],
        }

    # ---------------- 主流程 ----------------
    def handle_message(
        self,
        db: Session,
        session_id: str,
        message: str,
        user_id: Optional[int] = None,
        channel: str = "web",
    ) -> Dict[str, Any]:
        message = (message or "").strip()
        if not message:
            raise AppError("消息内容不能为空", code=4001)
        started = time.perf_counter()
        state = self._get_state(db, session_id, user_id, channel)
        with self._lock:
            state["slots"] = extract_slots(message, state["slots"])
            classification = classify(message, state["context"])
            primary = classification["primary"]
            codes = classification["intent_codes"]
            resolved = classification["resolved"]
            self._push_history(state, "user", message)

            if state.get("context", {}).get("pending_profile_confirmation"):
                if PROFILE_CONFIRM_RE.fullmatch(message):
                    fields = self._profile_fields_for_save(state)
                    content = "\n".join(f"{name}：{value}" for name, value in fields.items())
                    saved = self.external.profile_source_ingest(
                        content,
                        visitor_session_id=session_id,
                        source_channel=state.get("source_channel", channel),
                    )
                    state["context"].pop("pending_profile_confirmation", None)
                    if saved.get("status") == "saved":
                        state["context"].pop("pending_profile_snapshot", None)
                        reply = "已按您的确认保存这些资料，可用于后续咨询和项目研判。"
                    elif saved.get("status") == "mock":
                        state["context"].pop("pending_profile_snapshot", None)
                        reply = "当前服务处于联调模拟模式，已记录确认流程，但资料没有写入真实画像库。"
                    else:
                        reply = "画像资料暂时没有保存成功，您可以稍后再次确认保存。"
                        state["context"]["pending_profile_confirmation"] = True
                    result = {
                        "reply": reply, "handoff": None, "citations": [],
                        "recommendations": [], "clarify": False,
                        "pending_intents": [], "tokens": 0,
                    }
                    return self._finish(db, state, message, result, "slots", classification, started)
                if PROFILE_DECLINE_RE.fullmatch(message):
                    state["context"].pop("pending_profile_confirmation", None)
                    state["context"].pop("pending_profile_snapshot", None)
                    result = {
                        "reply": "好的，这些资料不会保存到画像中；您仍可继续咨询。",
                        "handoff": None, "citations": [], "recommendations": [],
                        "clarify": False, "pending_intents": [], "tokens": 0,
                    }
                    return self._finish(db, state, message, result, "slots", classification, started)
                current_fields = self._profile_fields_for_save(state)
                previous_fields = state["context"].get("pending_profile_snapshot", {})
                if current_fields != previous_fields:
                    prompt = self._profile_confirmation_prompt(state, revised=True)
                    result = {
                        "reply": prompt or "资料已更新。请核对后回复“确认保存”或“不保存”。",
                        "handoff": None, "citations": [], "recommendations": [],
                        "clarify": True, "pending_intents": [], "tokens": 0,
                    }
                    return self._finish(db, state, message, result, "slots", classification, started)
                if PROFILE_EDIT_RE.match(message):
                    result = {
                        "reply": "请直接说要修改的项目和新内容，例如“学历改成硕士”或“预算改成40万”。",
                        "handoff": None, "citations": [], "recommendations": [],
                        "clarify": True, "pending_intents": [], "tokens": 0,
                    }
                    return self._finish(db, state, message, result, "slots", classification, started)
                # 用户提出其他问题时，继续正常处理，不代替用户确认。
                state["context"].pop("pending_profile_confirmation", None)
                state["context"].pop("pending_profile_snapshot", None)

            # 正在回答画像补充问题时，接收一个字段即可；允许用户明确跳过。
            pending_profile = state.get("context", {}).get("pending_profile_field")
            profile_answer_with_question = False
            if pending_profile and PROFILE_SKIP_RE.fullmatch(message):
                skipped = state.setdefault("context", {}).setdefault("profile_skipped", [])
                if pending_profile not in skipped:
                    skipped.append(pending_profile)
                state["context"].pop("pending_profile_field", None)
                next_question = self._next_profile_question(state)
                confirmation = "" if next_question else self._profile_confirmation_prompt(state)
                result = {
                    "reply": "好的，这项先跳过。您可以继续咨询；需要推荐项目时也可以再补充。"
                    + (" " + next_question if next_question else "")
                    + ("\n\n" + confirmation if confirmation else ""),
                    "handoff": None,
                    "citations": [],
                    "recommendations": [],
                    "clarify": bool(next_question or confirmation),
                    "pending_intents": [],
                    "tokens": 0,
                }
                return self._finish(db, state, message, result, primary, classification, started)
            if pending_profile and state["slots"].get(pending_profile):
                state["context"].pop("pending_profile_field", None)
                if (
                    primary not in ("crisis", "sensitive", "complaint", "human_agent", "event_register")
                    and not phone_or_email(message)
                    and self._profile_answer_only(message)
                ):
                    result = {
                        "reply": "收到，我会用这项信息帮您筛选。",
                        "handoff": None,
                        "citations": [],
                        "recommendations": [],
                        "clarify": False,
                        "pending_intents": [],
                        "tokens": 0,
                    }
                    assessment = self._evaluate_profile(state)
                    next_question = self._next_profile_question(state, assessment)
                    if next_question:
                        result["reply"] += " " + next_question
                        result["clarify"] = True
                    else:
                        confirmation = self._profile_confirmation_prompt(state)
                        if confirmation:
                            result["reply"] += " " + confirmation
                            result["clarify"] = True
                    return self._finish(db, state, message, result, "slots", classification, started)
                profile_answer_with_question = True
            if pending_profile:
                # 用户换了话题，继续处理新问题，不反复追问旧字段。
                state["context"].pop("pending_profile_field", None)

            # 最新联系方式（供留资/报名使用）
            contact = state["slots"].get("contact")
            name = state["slots"].get("name")
            if not contact:
                found = phone_or_email(message)
                if found:
                    state["slots"]["contact"] = found
                    contact = found

            result: Dict[str, Any] = {
                "reply": "",
                "handoff": None,
                "citations": [],
                "recommendations": [],
                "clarify": False,
                "pending_intents": [],
                "tokens": 0,
            }
            llm_available = self.llm.is_available(db)

            # 1) 等待补充联系方式（转人工/留资）
            if state.get("pending_handoff") and primary not in ("complaint", "human_agent", "crisis", "sensitive"):
                pending = state["pending_handoff"]
                if contact:
                    attached = self.handoff.attach_contact(
                        pending["ticket_id"], contact, name=name
                    )
                    if attached:
                        state["lead_created"] = True
                        state["lead_id"] = attached.get("lead_id")
                        result["reply"] = (
                            "已收到您的联系方式，顾问会尽快与您联系。您也可以继续问其他问题。"
                        )
                        result["handoff"] = {
                            "ticket_id": pending["ticket_id"],
                            "lead_id": attached.get("lead_id"),
                            "status": "waiting" if not self.handoff.is_online() else "open",
                        }
                    else:
                        result["reply"] = "工单暂时无法更新，请稍后再试或拨打官方热线。"
                    state["pending_handoff"] = None
                    return self._finish(db, state, message, result, primary, classification, started)
                is_followup = pending.get("attempts", 0) < 1 and (
                    len(message) <= 20
                    or primary in ("slots", "unknown", "casual_chat")
                    or phone_or_email(message) is not None
                )
                if is_followup:
                    pending["attempts"] = pending.get("attempts", 0) + 1
                    result["reply"] = (
                        "方便留下您的手机号或邮箱吗？这样顾问上线后能第一时间联系您。"
                        "如果不方便，也可以稍后拨打官方热线咨询。"
                    )
                    return self._finish(db, state, message, result, primary, classification, started)
                state["pending_handoff"] = None

            # 2) 情绪危机
            if primary == "crisis":
                h = self._make_handoff(state, "crisis", extra="情绪危机，需优先人工干预", priority="high")
                result["reply"] = CRISIS_REPLY
                result["handoff"] = self._handoff_public(h)
                state["clarify_count"] = 0
                return self._finish(db, state, message, result, primary, classification, started)

            # 3) 敏感违规
            if primary == "sensitive":
                result["reply"] = SENSITIVE_REPLY
                state["clarify_count"] = 0
                return self._finish(db, state, message, result, primary, classification, started)

            # 4) 投诉 / 转人工
            if primary in ("complaint", "human_agent"):
                h = self._make_handoff(
                    state,
                    primary,
                    extra="投诉" if primary == "complaint" else "用户明确要求转人工",
                    priority="high" if primary == "complaint" else "normal",
                )
                prefix = "非常抱歉给您带来不好的体验，我已记录您的问题并转交人工顾问优先处理。" if primary == "complaint" else "好的，正在为您转接人工顾问。"
                reply = prefix + "\n" + h.get("message", "")
                if not contact:
                    reply += "\n您可以直接回复手机号或邮箱，方便顾问联系您。"
                    state["pending_handoff"] = {"ticket_id": h["ticket_id"], "attempts": 0, "intent": primary}
                result["reply"] = reply
                result["handoff"] = self._handoff_public(h)
                return self._finish(db, state, message, result, primary, classification, started)

            # 5) 活动报名（含待补信息的续答）
            pending_event = state.get("pending_event")
            continue_event = False
            if pending_event and primary not in ("course_recommend", "policy_query", "company_inquiry", "business_query", "faq"):
                chosen_id = pending_event.get("event_id")
                # 处理"第2个"等选择
                if chosen_id is None:
                    ids = pending_event.get("event_ids") or []
                    m = re.search(r"第?\s*([1-9])\s*(?:个|场|号)?", message)
                    if m and 1 <= int(m.group(1)) <= len(ids):
                        chosen_id = ids[int(m.group(1)) - 1]
                if chosen_id is not None and not missing_for_event(state["slots"]):
                    continue_event = True  # 选中了活动，继续走下方 event_register 处理
                elif primary in ("event_register", "slots", "unknown") or contact or name:
                    # 继续走活动处理
                    continue_event = True
                else:
                    state["pending_event"] = None
                    pending_event = None

            if primary == "event_register" or continue_event:
                if continue_event and primary != "event_register":
                    primary = "event_register"
                ev_res = self._handle_event(db, state, resolved, primary)
                result["reply"] = ev_res.get("reply", "")
                result["handoff"] = ev_res.get("handoff")
                result["pending_intents"] = _pending_secondary_intents(
                    classification, primary
                )
                if result["pending_intents"]:
                    labels = [item["label"] for item in result["pending_intents"]]
                    result["reply"] += (
                        "\n\n我先处理了活动问题。您还想继续了解“"
                        + "、".join(labels)
                        + "”吗？请回复具体问题，我会接着处理。"
                    )
                    result["clarify"] = True
                state["clarify_count"] = 0
                return self._finish(db, state, message, result, primary, classification, started)

            # 6) 多意图 / 单意图路由
            normal_codes = [
                c
                for c in codes
                if c in ("company_inquiry", "business_query", "policy_query", "faq", "course_recommend", "casual_chat")
            ]
            if not normal_codes and primary == "slots":
                # 单独留资
                h = self._make_handoff(state, "slots", extra="用户留下联系方式", priority="normal")
                result["reply"] = (
                    "已记录您的联系方式，顾问会尽快与您联系。" + (h.get("message") or "")
                )
                result["handoff"] = self._handoff_public(h)
                return self._finish(db, state, message, result, primary, classification, started)

            if not normal_codes:
                # unknown 或低置信度
                if classification["primary"] != "unknown" and classification["confidence"] >= 0.45:
                    normal_codes = [classification["primary"]]
                else:
                    state["clarify_count"] += 1
                    if state["clarify_count"] > self.settings.max_clarify_rounds:
                        state["clarify_count"] = 0
                        h = self._make_handoff(state, "unknown", extra="多轮未识别用户意图", priority="normal")
                        result["reply"] = (
                            "我连续几次没太理解您的需求，先为您转接人工顾问，避免继续耽误您的时间。您也可以留下手机号或邮箱。\n"
                            + (h.get("message") or "")
                        )
                        result["handoff"] = self._handoff_public(h)
                    else:
                        result["reply"] = MENU_REPLY
                        result["clarify"] = True
                    result["citations"] = []
                    result["recommendations"] = []
                    state["context"]["last_intent"] = classification["primary"]
                    return self._finish(db, state, message, result, classification["primary"], classification, started)

            primary_normal = primary if primary in normal_codes else normal_codes[0]
            result["pending_intents"] = _pending_secondary_intents(
                classification, primary_normal
            )
            secondary_codes = [item["intent"] for item in result["pending_intents"]]
            normal_codes = [primary_normal]

            segments: List[str] = []
            all_citations: List[Dict[str, Any]] = []
            all_recs: List[Dict[str, Any]] = []
            for code in normal_codes:
                if code == "course_recommend":
                    r = self._handle_recommend(db, state, resolved)
                    segments.append(r["reply"])
                    all_recs.extend(r.get("recommendations") or [])
                    result["clarify"] = bool(r.get("clarify"))
                    if r.get("handoff"):
                        result["handoff"] = r["handoff"]
                elif code == "casual_chat":
                    if len(normal_codes) == 1:
                        r = self._persona_reply(db, state, resolved)
                        segments.append(r["content"])
                        result["tokens"] = result.get("tokens", 0) + r.get("tokens", 0)
                    else:
                        segments.append(CASUAL_REPLIES[0])
                else:
                    r = self._handle_knowledge(db, state, resolved, code)
                    segments.append(r["reply"])
                    all_citations.extend(r.get("citations") or [])
                    if r.get("handoff"):
                        result["handoff"] = r["handoff"]

            result["reply"] = "\n\n".join([s for s in segments if s])
            if secondary_codes:
                labels = [item["label"] for item in result["pending_intents"]]
                result["reply"] += (
                    "\n\n我先处理了主要问题。您还想继续了解“"
                    + "、".join(labels)
                    + "”吗？请回复具体问题，我会接着处理。"
                )
                result["clarify"] = True
            if (
                not result.get("handoff")
                and not result.get("clarify")
                and primary_normal in ("course_recommend", "business_query", "policy_query")
                and (
                    primary_normal == "course_recommend"
                    or profile_answer_with_question
                    or PROFILE_TRIGGER_RE.search(message)
                    or PROFILE_STUDY_RE.search(message)
                )
            ):
                state["context"]["profile_capture_active"] = True
                assessment = self._evaluate_profile(state)
                followup = self._next_profile_question(state, assessment)
                if followup:
                    result["reply"] += "\n\n" + followup
                    result["clarify"] = True
                else:
                    confirmation = self._profile_confirmation_prompt(state)
                    if confirmation:
                        result["reply"] += "\n\n" + confirmation
                        result["clarify"] = True
            result["citations"] = all_citations
            result["recommendations"] = all_recs
            state["context"]["last_intent"] = primary
            if state["slots"].get("country"):
                state["context"]["last_country"] = state["slots"]["country"]

            # 未登录/已登录用户顺手留下联系方式：自动沉淀线索（只做一次）
            if contact and not state.get("lead_created") and not result.get("handoff"):
                try:
                    h = self._make_handoff(state, primary, extra="对话中留下联系方式", priority="normal")
                    result["handoff"] = self._handoff_public(h)
                    result["reply"] += (
                        "\n已收到您的联系方式，顾问会尽快与您联系。" + (h.get("message") or "")
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("自动留资失败：%s", exc)

            return self._finish(db, state, message, result, primary, classification, started)

    def _finish(
        self,
        db: Session,
        state: Dict[str, Any],
        user_message: str,
        result: Dict[str, Any],
        primary: str,
        classification: Dict[str, Any],
        started: float,
    ) -> Dict[str, Any]:
        reply = mask_text(_strip_think_blocks(result.get("reply") or ""))
        self._push_history(state, "assistant", reply)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        llm_available = self.llm.is_available(db)
        mode = "llm" if llm_available else "rule_based"
        self._persist(
            db,
            state,
            user_message,
            reply,
            primary,
            int(result.get("tokens") or 0),
            elapsed_ms,
        )
        return {
            "session_id": state["session_id"],
            "source_channel": state.get("source_channel", "web"),
            "channel": state.get("last_channel", "web"),
            "reply": reply,
            "intents": classification.get("intents", []),
            "intent_codes": classification.get("intent_codes", []),
            "primary_intent": primary,
            "confidence": classification.get("confidence", 0.0),
            "is_multi": classification.get("is_multi", False),
            "resolved_query": classification.get("resolved", user_message),
            "slots": {
                k: (mask_text(v) if k == "contact" and isinstance(v, str) else v)
                for k, v in state["slots"].items()
                if v not in (None, "")
            },
            "citations": result.get("citations") or [],
            "recommendations": result.get("recommendations") or [],
            "handoff": result.get("handoff"),
            "lead_id": state.get("lead_id"),
            "clarify": bool(result.get("clarify")),
            "pending_intents": result.get("pending_intents") or [],
            "mode": mode,
            "service_status": {
                "llm_available": llm_available,
                "degraded": not llm_available,
            },
        }
