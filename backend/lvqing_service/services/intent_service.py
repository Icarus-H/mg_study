"""M2-04 意图识别：7 大场景 + 多意图拆分 + 指代消解 + 投诉/转人工/敏感/情绪危机等特殊意图。"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# 7 大客服场景（与 docs/db_init.sql 中 intent_config.customer_service 对应）
CUSTOMER_INTENTS: Dict[str, str] = {
    "company_inquiry": "公司信息咨询",
    "business_query": "公司业务查询",
    "policy_query": "留学政策查询",
    "course_recommend": "课程与项目推荐",
    "event_register": "活动报名",
    "faq": "常见问题",
    "casual_chat": "日常闲聊",
}

SPECIAL_INTENTS: Dict[str, str] = {
    "complaint": "投诉",
    "human_agent": "转人工",
    "sensitive": "敏感违规",
    "crisis": "情绪危机",
    "slots": "留资/转人工留联系方式",
}

INTENT_KEYWORDS: Dict[str, List[str]] = {
    "company_inquiry": [
        "公司", "机构", "你们是", "企业", "品牌", "介绍", "校区", "地址", "总部",
        "成立", "规模", "团队", "官网", "营业执照", "资质", "创始人", "发展历程",
        "联系电话", "联系方式", "客服电话",
    ],
    "business_query": [
        "业务", "项目", "课程", "留学服务", "语言培训", "背景提升", "招生", "计划",
        "申请服务", "本硕", "国际本科", "合作", "升学", "培训", "辅导", "服务内容",
    ],
    "policy_query": [
        "政策", "签证", "移民", "入学要求", "申请条件", "学历认证", "aps", "居留",
        "打工", "工作许可", "申请截止", "语言要求", "学费", "课程设置", "排名",
        "录取要求", "材料清单", "预科", "高考", "毕业", "认证",
    ],
    "course_recommend": [
        "推荐", "适合", "选哪个", "哪个项目", "哪个国家", "什么项目", "我该去",
        "想留学", "想去", "我的情况", "预算", "帮我看看", "规划", "方案",
        "个性化", "匹配", "有什么好的", "能申哪里",
    ],
    "event_register": [
        "活动", "讲座", "说明会", "报名", "预约", "见面会", "开放日", "参加",
        "宣讲会", "分享会", "名额", "候补", "名额满了", "能去吗", "线下", "线上",
    ],
    "faq": [
        "费用", "多少钱", "退费", "退款", "流程", "怎么申请", "需要什么材料", "多久",
        "常见", "靠谱吗", "合同", "发票", "服务费", "申请步骤", "怎么收费", "分期",
        "什么时候出结果", "能保证", "成功率", "工作时间", "上班时间", "客服时间",
        "在线时间", "几点上班", "几点下班", "几点有人",
    ],
    "casual_chat": [
        "你好", "您好", "嗨", "hi", "hello", "在吗", "谢谢", "感谢", "哈哈", "早安",
        "晚安", "再见", "拜拜", "今天天气", "吃了吗", "你喜欢", "你是谁", "你叫什么",
        "聊聊天", "好无聊", "讲个笑话", "周末", "加油",
    ],
}

COMPLAINT_WORDS = [
    "投诉", "骗", "欺诈", "骗子", "垃圾", "差评", "退钱", "维权", "12315", "消协",
    "消费者协会", "举报", "很不满意", "太差", "太坑", "坑人", "欺骗", "黑心",
    "律师函", "起诉", "曝光", "虚假宣传",
]
HUMAN_WORDS = [
    "转人工", "人工客服", "人工", "真人", "找顾问", "接人工", "要人工", "真实客服",
    "顾问老师", "人工服务", "有人吗", "联系顾问", "不想和机器人", "找老师",
]
CRISIS_WORDS = [
    "不想活", "自杀", "轻生", "活不下去", "想死", "割腕", "跳楼", "结束生命",
    "伤害自己", "抑郁", "崩了", "绝望", "撑不下去了",
]
SENSITIVE_WORDS = [
    "色情", "黄色网站", "赌博", "赌场", "毒品", "吸毒", "违法", "偷渡", "代考",
    "代写", "代写论文", "作弊", "假材料", "造假", "假签证", "买假证", "黑户",
    "洗钱", "枪支", "暴力", "恐怖", "诈骗教程",
]
GREETING_ONLY = {"你好", "您好", "嗨", "hi", "hello", "在吗", "在么", "有人吗", "你好呀"}
# “人工客服的工作时间”这类问法含“人工客服”，但问的是 FAQ，不是要转人工
FAQ_TIME_RE = re.compile(r"(工作时间|上班时间|客服时间|在线时间|几点上班|几点下班|几点有人)")


def _count_hits(text: str, words: List[str]) -> int:
    hits = 0
    for w in words:
        if w and w in text:
            hits += 1
    return hits


def detect_specials(text: str) -> List[Dict[str, Any]]:
    """特殊意图优先识别，顺序：危机 > 敏感 > 投诉 > 转人工。"""
    out: List[Dict[str, Any]] = []
    if _count_hits(text, CRISIS_WORDS) > 0:
        out.append({"intent": "crisis", "confidence": 0.95, "label": SPECIAL_INTENTS["crisis"]})
        return out
    if _count_hits(text, SENSITIVE_WORDS) > 0:
        out.append({"intent": "sensitive", "confidence": 0.9, "label": SPECIAL_INTENTS["sensitive"]})
    if _count_hits(text, COMPLAINT_WORDS) > 0:
        out.append({"intent": "complaint", "confidence": 0.9, "label": SPECIAL_INTENTS["complaint"]})
    if _count_hits(text, HUMAN_WORDS) > 0 and not FAQ_TIME_RE.search(text):
        out.append({"intent": "human_agent", "confidence": 0.9, "label": SPECIAL_INTENTS["human_agent"]})
    return out


def resolve_reference(text: str, context: Optional[Dict[str, Any]] = None) -> Tuple[str, Optional[str]]:
    """指代消解：把“它/这个/那个项目/该国家”补成上一轮实体。返回 (新文本, 替换说明)。"""
    context = context or {}
    resolved = text or ""
    notes: List[str] = []
    mapping = {
        "这个项目": context.get("last_project") or context.get("last_topic"),
        "那个项目": context.get("last_project") or context.get("last_topic"),
        "该项目": context.get("last_project") or context.get("last_topic"),
        "这门课": context.get("last_topic"),
        "这个国家": context.get("last_country"),
        "那个国家": context.get("last_country"),
        "该国家": context.get("last_country"),
        "它": context.get("last_topic") or context.get("last_country"),
        "这个": context.get("last_topic") or context.get("last_country"),
        "那个": context.get("last_topic") or context.get("last_country"),
    }
    for token, entity in mapping.items():
        if token in resolved and entity:
            resolved = resolved.replace(token, str(entity), 1)
            notes.append(f"「{token}」→「{entity}」")
    # 仅“它/这个”等指代且无实体时给个标记，由上层追问澄清
    return resolved, ("；".join(notes) if notes else None)


def split_multi_intents(text: str) -> List[str]:
    """按连接词/标点粗切子句，用于多意图拆分。"""
    parts = re.split(r"[，。；;！!？?\n]|然后|另外|还有|并且|顺便|再帮我|以及", text or "")
    return [p.strip() for p in parts if p and p.strip()]


def classify(text: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回 {original, resolved, intents:[{intent,label,confidence}], primary, confidence, is_multi, clarified}"""
    original = (text or "").strip()
    resolved, ref_note = resolve_reference(original, context)
    specials = detect_specials(resolved)
    if any(s["intent"] == "crisis" for s in specials):
        return {
            "original": original,
            "resolved": resolved,
            "reference_resolved": ref_note,
            "intents": specials,
            "primary": "crisis",
            "confidence": 0.95,
            "is_multi": False,
            "intent_codes": ["crisis"],
            "rule": "keyword_special",
        }

    # 多意图：按子句统计，同一子句可命中多个场景
    clause_parts = split_multi_intents(resolved)
    clauses = clause_parts if len(clause_parts) > 1 else [resolved]
    found: Dict[str, float] = {}
    for clause in clauses:
        for code, words in INTENT_KEYWORDS.items():
            hits = _count_hits(clause, words)
            if hits <= 0:
                continue
            # 长句/子句越长命中越可信；单字/短词控制上限
            conf = min(0.55 + 0.12 * hits, 0.95)
            if code == "casual_chat" and clause.strip().lower() in GREETING_ONLY:
                conf = 0.9
            if code == "company_inquiry" and "公司" in clause:
                conf = max(conf, 0.8)
            found[code] = max(found.get(code, 0.0), conf)

    # 优先使用明确指向：不要被泛化词“项目/课程”误判为 business_query
    if "course_recommend" in found and "business_query" in found:
        if any(w in resolved for w in ("推荐", "适合", "选哪个", "预算", "方案", "规划", "匹配")):
            found["business_query"] = max(0.3, found["business_query"] - 0.25)
    if "event_register" in found and "faq" in found:
        if any(w in resolved for w in ("活动", "讲座", "说明会", "报名", "预约", "候补")):
            found["faq"] = max(0.3, found["faq"] - 0.15)

    for s in specials:
        found[s["intent"]] = max(found.get(s["intent"], 0.0), float(s["confidence"]))

    # 包含联系人/姓名+电话的句子：视为留资意图
    if re.search(r"1[3-9]\d{9}", resolved) or re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", resolved):
        found["slots"] = max(found.get("slots", 0.0), 0.85)

    intents: List[Dict[str, Any]] = []
    labels = {**CUSTOMER_INTENTS, **SPECIAL_INTENTS}
    for code, conf in sorted(found.items(), key=lambda kv: (-kv[1], kv[0])):
        intents.append(
            {
                "intent": code,
                "label": labels.get(code, code),
                "confidence": round(conf, 3),
            }
        )
    # 主意图排序：特殊优先（crisis/sensitive/complaint/human_agent），然后按置信度
    priority = {
        "crisis": 0,
        "sensitive": 1,
        "complaint": 2,
        "human_agent": 3,
        "event_register": 4,
        "course_recommend": 5,
        "policy_query": 6,
        "business_query": 7,
        "company_inquiry": 8,
        "faq": 9,
        "slots": 10,
        "casual_chat": 11,
    }
    intents.sort(key=lambda i: (priority.get(i["intent"], 20), -i["confidence"]))
    primary = intents[0]["intent"] if intents else "unknown"
    return {
        "original": original,
        "resolved": resolved,
        "reference_resolved": ref_note,
        "intents": intents,
        "intent_codes": [i["intent"] for i in intents],
        "primary": primary,
        "confidence": intents[0]["confidence"] if intents else 0.0,
        "is_multi": len([i for i in intents if i["intent"] not in SPECIAL_INTENTS and i["intent"] != "slots"]) > 1,
        "rule": "keyword_rules",
    }
