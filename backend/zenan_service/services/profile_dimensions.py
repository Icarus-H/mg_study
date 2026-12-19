"""M1-03 画像维度目录、渠道先验与产品权重初稿（版本化常量）。

纯配置，不含逻辑。修改这里的内容时同步升级对应的 *_VERSION 常量。
维度目录与渠道先验来自《M1-03 用户画像规则引擎 v2 方案》§3、§4。
"""

from __future__ import annotations

FIELD_CATALOG_VERSION = "field-2026-12-18-v1"
DIMENSION_CATALOG_VERSION = "dim-2026-12-18-v1"
PRIOR_VERSION = "prior-2026-12-18-v1"

# ---------------------------------------------------------------------------
# 画像维度目录（14 个）
# ---------------------------------------------------------------------------
DIMENSIONS: list[dict] = [
    {
        "key": "abroad_intent",
        "name": "留学意愿",
        "question": "你（或孩子）出国留学的意愿有多强？是否已有目标国家？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "economic_base",
        "name": "经济基础",
        "question": "家庭可承担的年预算大概是多少？年收入区间在哪个范围？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "urgency",
        "name": "升学紧迫度",
        "question": "计划什么时候入学？是今年、明年还是更晚？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "degree_upgrade",
        "name": "学历提升诉求",
        "question": "主要目标是提升学历（专升本 / 升硕）还是其他？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "employment_demand",
        "name": "就业需求",
        "question": "是否希望毕业就能就业 / 有就业安置保障？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "time_sensitivity",
        "name": "时间成本敏感度",
        "question": "对学制长短 / 拿证速度有多在意？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "english_ability",
        "name": "英语基础",
        "question": "目前英语水平如何？有雅思 / 托福成绩吗？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "family_support",
        "name": "家庭支持度",
        "question": "家人对出国留学 / 海外就业的态度是支持还是反对？",
        "derivation": "llm",
        "volatile": True,
    },
    {
        "key": "hands_on",
        "name": "动手能力",
        "question": "平时是否喜欢动手操作、实训类学习？",
        "derivation": "llm",
        "volatile": False,
    },
    {
        "key": "learning_attitude",
        "name": "学习态度",
        "question": "是否愿意接受严格的封闭式实训 / 集训管理？",
        "derivation": "llm",
        "volatile": False,
    },
    {
        "key": "policy_awareness",
        "name": "政策认知",
        "question": "是否了解并关注目标国家的留学 / 就业 / 移民相关政策？",
        "derivation": "llm",
        "volatile": False,
    },
    {
        "key": "migration_intent",
        "name": "移民/长期居留意向",
        "question": "是否有毕业后长期留在当地工作 / 移民的打算？",
        "derivation": "rule+llm",
        "volatile": True,
    },
    {
        "key": "language_potential",
        "name": "语言学习潜力",
        "question": "是否愿意从头学习一门新语言（如德语）？",
        "derivation": "rule+llm",
        "volatile": False,
    },
    {
        "key": "logical_thinking",
        "name": "逻辑思维能力",
        "question": "是否擅长逻辑分析 / 数学 / 技术类内容？",
        "derivation": "llm",
        "volatile": False,
    },
]

DIMENSION_BY_KEY: dict[str, dict] = {d["key"]: d for d in DIMENSIONS}
DIMENSION_KEYS: list[str] = [d["key"] for d in DIMENSIONS]

# 只能由 LLM 打分的维度（无规则派生）
LLM_ONLY_DIMENSIONS = {
    "family_support",
    "hands_on",
    "learning_attitude",
    "policy_awareness",
    "logical_thinking",
}

# ---------------------------------------------------------------------------
# 证据来源先验（9 类）
# ---------------------------------------------------------------------------
SOURCE_PRIORS: dict[str, float] = {
    "employee_verified": 0.98,  # 员工确认卡 / 人工核对
    "employee_entry": 0.90,  # 员工录入
    "official_form": 0.80,   # 官方报名表 / 线下登记
    "doc_extract": 0.70,     # 简历/文件抽取（再乘抽取置信度）
    "import": 0.65,          # 批量导入
    "agent_chat": 0.65,      # 客服 Agent 会话抽取
    "self_form": 0.55,       # 学生自填
    "llm_infer": 0.40,       # LLM 推断 / 摘要生成
    "rule_derive": 0.95,     # 规则派生（再乘输入置信度）
}

# 规则派生来源需要乘「输入置信度」的来源
CONFIDENCE_MULTIPLIED_SOURCES = {"doc_extract", "rule_derive"}

# 易变字段：随时间衰减（半衰期 90 天）
VOLATILE_FIELDS: set[str] = {
    "core_demand",
    "budget",
    "annual_income_range",
    "timeline",
    "ielts",
    "toefl",
    "german_level",
    "language_ability",
    "language_scores",
    "intended_country",
    "intended_major",
    "intended_degree",
    "target_project",
    "profile_summary",
}
HALF_LIFE_DAYS = 90
MIN_ATTENUATION = 0.2

# 引擎额外字段（不在 M1-02 的 FIELD_ORDER 里，由调用方/LLM 直接提供）
EXTRA_ENGINE_FIELDS = ["annual_income_range", "language_ability", "target_project"]

# ---------------------------------------------------------------------------
# 画像整体置信度：核心字段加权
# ---------------------------------------------------------------------------
CORE_FIELD_WEIGHTS: dict[str, float] = {
    "name": 0.08,
    "age": 0.15,
    "education": 0.15,
    "phone": 0.05,
    "email": 0.03,
    "budget": 0.15,
    "annual_income_range": 0.10,
    "intended_country": 0.10,
    "intended_degree": 0.07,
    "core_demand": 0.12,
}

# ---------------------------------------------------------------------------
# 年龄-学历一致性合理区间（education 归一化枚举 -> (min_age, max_age)）
# ---------------------------------------------------------------------------
AGE_EDUCATION_BOUNDS: dict[str, tuple[int, int]] = {
    "junior_high_reading": (12, 18),
    "junior_high_graduated": (12, 25),
    "senior_high_grade2": (14, 22),
    "senior_high_graduated": (15, 30),
    "vocational_student": (15, 30),
    "vocational_graduated": (15, 35),
    "college_student": (16, 35),
    "college_graduated": (17, 45),
    "bachelor_student": (17, 35),
    "bachelor_graduated": (19, 45),
    "other": (14, 60),
}

# ---------------------------------------------------------------------------
# 产品权重初稿（规则里未带 score_model 时的回退）
# 权重之和按 1.0 设计，引擎会再归一化，不要求严格等于 1。
# ---------------------------------------------------------------------------
DEFAULT_TIER_THRESHOLDS = {"high": 80, "medium": 60}

PRODUCT_SCORE_MODELS: dict[str, dict] = {
    "新加坡国际本硕升学计划": {
        "dimensions": [
            {"key": "abroad_intent", "weight": 0.25},
            {"key": "economic_base", "weight": 0.20},
            {"key": "english_ability", "weight": 0.15},
            {"key": "degree_upgrade", "weight": 0.15},
            {"key": "urgency", "weight": 0.10},
            {"key": "family_support", "weight": 0.10},
            {"key": "time_sensitivity", "weight": 0.05},
        ],
        "min_coverage": 0.5,
        "confidence_floor": 0.6,
        "tier_thresholds": dict(DEFAULT_TIER_THRESHOLDS),
    },
    "中德精英人才共建计划": {
        "dimensions": [
            {"key": "abroad_intent", "weight": 0.15},
            {"key": "economic_base", "weight": 0.15},
            {"key": "employment_demand", "weight": 0.20},
            {"key": "hands_on", "weight": 0.15},
            {"key": "logical_thinking", "weight": 0.10},
            {"key": "learning_attitude", "weight": 0.10},
            {"key": "language_potential", "weight": 0.10},
            {"key": "policy_awareness", "weight": 0.05},
        ],
        "min_coverage": 0.5,
        "confidence_floor": 0.6,
        "tier_thresholds": dict(DEFAULT_TIER_THRESHOLDS),
    },
}

# 中文产品名到规则 product_line 的别名（暂不需要，保留扩展位）


def dimensions_catalog() -> dict:
    """返回 /dimensions 接口用的完整目录。"""
    return {
        "catalog_version": DIMENSION_CATALOG_VERSION,
        "field_catalog_version": FIELD_CATALOG_VERSION,
        "prior_version": PRIOR_VERSION,
        "dimensions": DIMENSIONS,
        "source_priors": SOURCE_PRIORS,
        "volatile_fields": sorted(VOLATILE_FIELDS),
        "half_life_days": HALF_LIFE_DAYS,
        "product_score_models": PRODUCT_SCORE_MODELS,
    }
