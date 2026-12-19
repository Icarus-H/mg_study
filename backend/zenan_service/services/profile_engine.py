"""M1-03 用户画像规则引擎（纯函数，无 DB/网络依赖）。

流程：证据/字段 -> 字段置信度 -> 14 维画像分 -> 产品硬门槛四态 + 适配分。
所有入口函数都支持显式传入 now，便于测试与回放。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from backend.zenan_service.services.profile_dimensions import (
    AGE_EDUCATION_BOUNDS,
    CORE_FIELD_WEIGHTS,
    DEFAULT_TIER_THRESHOLDS,
    DIMENSION_BY_KEY,
    DIMENSION_CATALOG_VERSION,
    DIMENSION_KEYS,
    FIELD_CATALOG_VERSION,
    HALF_LIFE_DAYS,
    MIN_ATTENUATION,
    PRIOR_VERSION,
    PRODUCT_SCORE_MODELS,
    SOURCE_PRIORS,
    VOLATILE_FIELDS,
)
from backend.zenan_service.services.profile_fields import is_same_value, normalize_field

SUPPORTED_OPS = {"eq", "in", "between", "gte", "lte"}
ELIGIBILITY_LABELS = {
    "matched": "符合",
    "needs_info": "待补充",
    "not_matched": "不符合",
    "unknown": "无法判断",
}
TIER_LABELS = {
    "high": "高适配",
    "medium": "中适配",
    "low": "低适配",
    "insufficient": "画像不足，先补信息",
    "review": "待复核",
    "needs_info": "待补充",
    "not_matched": "不符合",
    "unknown": "无法判断",
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def _round(value: Any, digits: int = 4) -> Any:
    if value is None:
        return None
    return round(float(value), digits)


def _now_utc(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _parse_time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        text = text.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    dt = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
            else:
                return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _text_of(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(str(v) for v in value)
    if isinstance(value, dict):
        return " ".join(str(v) for v in value.values())
    return str(value)


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _values_equal(a: Any, b: Any) -> bool:
    an, bn = _as_number(a), _as_number(b)
    if an is not None and bn is not None:
        return abs(an - bn) < 1e-9
    return is_same_value(a, b) or str(a) == str(b)


def parse_income_range(value: Any) -> tuple[float, float] | None:
    """把「30-50万」「50万以上」「10万以下」「30万」解析为 (min_rmb, max_rmb)。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
    if not nums:
        return None
    if "万" in text or re.search(r"\dw\b", text, re.I):
        factor = 10000
    elif "元" in text:
        factor = 1
    else:
        factor = 10000 if max(nums) <= 100 else 1

    def money(n: float) -> float:
        return round(n * factor)

    if "以上" in text or "不低于" in text or "至少" in text:
        lo = money(nums[0])
        return (lo, lo * 1.5)
    if "以下" in text or "不超过" in text or "以内" in text:
        return (0.0, money(nums[0]))
    lo = money(nums[0])
    hi = money(nums[-1]) if len(nums) > 1 else lo
    if lo > hi:
        lo, hi = hi, lo
    return (lo, hi)


# ---------------------------------------------------------------------------
# 字段置信度
# ---------------------------------------------------------------------------
def compute_field_states(
    fields: dict[str, Any] | None,
    evidence: list[Any] | None = None,
    *,
    source_type: str = "agent_chat",
    now: datetime | None = None,
) -> dict[str, Any]:
    """把 fields 与证据合成为每个字段的主值 + 置信度 + 冲突/锁定标记。"""
    now = _now_utc(now)
    warnings: list[dict] = []
    facts: dict[str, Any] = {}
    for key, raw in (fields or {}).items():
        field = str(key).strip()
        if not field:
            continue
        normalized = normalize_field(field, raw)
        if normalized is None:
            if raw not in (None, "", [], {}):
                warnings.append({
                    "code": "field_invalid",
                    "fields": [field],
                    "severity": "warning",
                    "message": f"字段 {field} 的值无法标准化，已忽略",
                })
            continue
        facts[field] = normalized[0]

    default_prior = SOURCE_PRIORS.get(source_type)
    if default_prior is None:
        default_prior = 0.5
        warnings.append({
            "code": "unknown_source_type",
            "fields": [],
            "severity": "warning",
            "message": f"未知 source_type：{source_type}，按 0.5 先验处理",
        })

    # 1) 归一证据 + 同来源同 field 去重（保留最新/权重更高的一条）
    deduped: dict[str, dict[tuple, dict]] = {}
    for idx, raw in enumerate(evidence or []):
        if hasattr(raw, "model_dump"):
            raw = raw.model_dump()
        if not isinstance(raw, dict):
            warnings.append({
                "code": "evidence_invalid",
                "fields": [],
                "severity": "warning",
                "message": "存在非法证据条目，已忽略",
            })
            continue
        field = str(raw.get("field_key") or raw.get("field") or "").strip()
        if not field:
            warnings.append({
                "code": "evidence_missing_field",
                "fields": [],
                "severity": "warning",
                "message": "证据缺少 field_key，已忽略",
            })
            continue
        normalized = normalize_field(field, raw.get("value"))
        if normalized is None:
            warnings.append({
                "code": "evidence_value_invalid",
                "fields": [field],
                "severity": "warning",
                "message": f"证据字段 {field} 的值无法标准化，已忽略",
            })
            continue
        value = normalized[0]
        ev_source = str(raw.get("source_type") or "").strip()
        prior = raw.get("base_prior")
        if prior is None:
            if ev_source not in SOURCE_PRIORS:
                warnings.append({
                    "code": "evidence_source_unknown",
                    "fields": [field],
                    "severity": "warning",
                    "message": f"证据来源 {ev_source or '(空)'} 未知且无 base_prior，已忽略",
                })
                continue
            prior = SOURCE_PRIORS[ev_source]
        try:
            prior = _clamp(float(prior))
        except (TypeError, ValueError):
            warnings.append({
                "code": "evidence_prior_invalid",
                "fields": [field],
                "severity": "warning",
                "message": "证据 base_prior 非法，已忽略",
            })
            continue

        conf_factor = 1.0
        if ev_source in ("doc_extract", "rule_derive") and raw.get("confidence") is not None:
            try:
                conf_factor = _clamp(float(raw.get("confidence")))
            except (TypeError, ValueError):
                conf_factor = 1.0
        weight = prior * conf_factor

        observed_at = _parse_time(raw.get("observed_at")) or now
        if field in VOLATILE_FIELDS:
            age_days = max(0.0, (now - observed_at).total_seconds() / 86400.0)
            attenuation = max(MIN_ATTENUATION, 0.5 ** (age_days / HALF_LIFE_DAYS))
        else:
            attenuation = 1.0
        weight *= attenuation

        locked = bool(raw.get("is_manual_lock")) or ev_source == "employee_verified"
        source_ref = str(raw.get("source_ref") or "").strip()
        dedupe_key = (ev_source, source_ref) if source_ref else (ev_source, f"__anon__{idx}")
        entry = {
            "value": value,
            "weight": weight,
            "locked": locked,
            "observed_at": observed_at,
            "source_type": ev_source,
            "source_ref": source_ref,
        }
        bucket = deduped.setdefault(field, {})
        prev = bucket.get(dedupe_key)
        if prev is None:
            bucket[dedupe_key] = entry
        elif is_same_value(prev["value"], value):
            if weight > prev["weight"]:
                prev["weight"] = weight
            if observed_at > prev["observed_at"]:
                prev["observed_at"] = observed_at
            prev["locked"] = prev["locked"] or locked
        elif observed_at > prev["observed_at"] or (
            observed_at == prev["observed_at"] and weight > prev["weight"]
        ):
            bucket[dedupe_key] = entry

    # 2) 每个字段按值分组，噪声 OR 求组置信度
    field_result: dict[str, dict] = {}
    for field, bucket in deduped.items():
        groups: list[dict] = []
        for entry in bucket.values():
            for group in groups:
                if is_same_value(group["value"], entry["value"]):
                    group["entries"].append(entry)
                    break
            else:
                groups.append({"value": entry["value"], "entries": [entry]})

        for group in groups:
            remaining = 1.0
            for entry in group["entries"]:
                remaining *= 1.0 - min(max(entry["weight"], 0.0), 0.999)
            group["confidence"] = min(0.99, 1.0 - remaining)
            group["locked"] = any(entry["locked"] for entry in group["entries"])
            group["observed_at"] = max(entry["observed_at"] for entry in group["entries"])

        groups.sort(key=lambda g: (g["confidence"], g["observed_at"]), reverse=True)
        locked_groups = [g for g in groups if g["locked"]]
        if locked_groups:
            primary = locked_groups[0]
            needs_review = len(locked_groups) > 1
            final_confidence = primary["confidence"]
        else:
            primary = groups[0]
            if len(groups) > 1:
                second = groups[1]
                denom = primary["confidence"] + second["confidence"]
                ratio = second["confidence"] / denom if denom > 0 else 0.0
                final_confidence = primary["confidence"] * (1.0 - 0.5 * ratio)
                needs_review = ratio >= 0.5
            else:
                final_confidence = primary["confidence"]
                needs_review = False

        if field in facts and not is_same_value(facts[field], primary["value"]):
            warnings.append({
                "code": "field_evidence_mismatch",
                "fields": [field],
                "severity": "warning",
                "message": f"字段 {field} 的 fields 值与证据主值不一致，已采用证据主值",
            })
        field_result[field] = {
            "value": primary["value"],
            "confidence": _round(min(0.99, final_confidence)),
            "needs_review": needs_review,
            "locked": bool(locked_groups),
            "locked_by": "employee" if locked_groups else None,
            "candidates": [
                {"value": g["value"], "confidence": _round(g["confidence"])}
                for g in groups
            ],
        }

    # 3) 只有 fields、没有证据的字段：按 source_type 给先验
    for field, value in facts.items():
        if field in field_result:
            continue
        field_result[field] = {
            "value": value,
            "confidence": _round(_clamp(default_prior)),
            "needs_review": False,
            "locked": False,
            "locked_by": None,
            "candidates": [],
        }

    # 4) 一致性检查 + 扣分
    consistency_warnings = _consistency_checks(field_result)
    warnings.extend(consistency_warnings)
    violation_counts: dict[str, int] = {}
    for item in consistency_warnings:
        for field in item.get("fields") or []:
            violation_counts[field] = violation_counts.get(field, 0) + 1
    for field, count in violation_counts.items():
        state = field_result.get(field)
        if state is None:
            continue
        state["confidence"] = _round(max(0.3, state["confidence"] - 0.1 * count))

    portrait_confidence = _portrait_confidence(field_result)
    return {
        "fields": field_result,
        "warnings": warnings,
        "portrait_confidence": portrait_confidence,
        "source_type": source_type,
    }


def _portrait_confidence(field_state: dict[str, dict]) -> float:
    total_weight = 0.0
    total = 0.0
    for field, weight in CORE_FIELD_WEIGHTS.items():
        state = field_state.get(field)
        if state is None:
            continue
        total_weight += weight
        total += weight * state["confidence"]
    return _round(total / total_weight) if total_weight > 0 else 0.0


def _consistency_checks(field_state: dict[str, dict]) -> list[dict]:
    warnings: list[dict] = []

    age_state = field_state.get("age")
    edu_state = field_state.get("education")
    if age_state and edu_state:
        age = _as_number(age_state["value"])
        bounds = AGE_EDUCATION_BOUNDS.get(str(edu_state["value"]))
        if age is not None and bounds is not None:
            low, high = bounds
            if not (low <= age <= high):
                warnings.append({
                    "code": "consistency_age_education",
                    "fields": ["age", "education"],
                    "severity": "warning",
                    "message": f"年龄 {int(age)} 与学历 {edu_state['value']} 不一致（合理区间 {low}-{high} 岁）",
                })

    budget_state = field_state.get("budget")
    income_state = field_state.get("annual_income_range")
    if budget_state and income_state:
        budget = budget_state["value"]
        income = parse_income_range(income_state["value"])
        if isinstance(budget, dict) and income is not None:
            max_income = income[1]
            min_budget = _as_number(budget.get("min_rmb"))
            period = budget.get("period")
            if min_budget is not None and max_income > 0:
                limit = max_income * (3.0 if period == "year" else 4.0)
                if min_budget > limit:
                    warnings.append({
                        "code": "consistency_budget_income",
                        "fields": ["budget", "annual_income_range"],
                        "severity": "warning",
                        "message": "预算明显高于家庭年收入可支撑水平，请确认",
                    })

    project_state = field_state.get("target_project")
    if project_state and age_state:
        project = _text_of(project_state["value"])
        age = _as_number(age_state["value"])
        if age is not None:
            if any(k in project for k in ("航空", "酒店", "6+6", "9+6")) and age < 17:
                warnings.append({
                    "code": "consistency_project_age",
                    "fields": ["target_project", "age"],
                    "severity": "warning",
                    "message": "航空 / 酒店类就业班要求年龄满 17 岁",
                })
            if "2+2" in project and "0.5" not in project and "1+2" not in project and age > 17:
                warnings.append({
                    "code": "consistency_project_age",
                    "fields": ["target_project", "age"],
                    "severity": "warning",
                    "message": "2+2 定向培养班面向初中毕业生（约 14-16 岁），请确认年龄",
                })
    return warnings


# ---------------------------------------------------------------------------
# 维度分
# ---------------------------------------------------------------------------
def _income_score(value: Any) -> float | None:
    parsed = parse_income_range(value)
    if parsed is None:
        return None
    low, high = parsed
    text = str(value)
    if "以上" in text or low >= 500000:
        return 0.9
    if low >= 300000:
        return 0.75
    if low >= 200000:
        return 0.6
    if low >= 100000:
        return 0.4
    return 0.25


def _budget_score(budget: Any) -> float | None:
    if not isinstance(budget, dict):
        return None
    low = _as_number(budget.get("min_rmb"))
    if low is None or low <= 0:
        return None
    period = budget.get("period")
    if period == "year":
        thresholds = [(200000, 0.9), (150000, 0.75), (100000, 0.6), (50000, 0.4)]
    else:
        thresholds = [(400000, 0.9), (250000, 0.75), (150000, 0.6), (80000, 0.4)]
    for threshold, score in thresholds:
        if low >= threshold:
            return score
    return 0.25


def _timeline_urgency(timeline: Any, ref_year: int) -> float | None:
    text = _text_of(timeline)
    if not text:
        return None
    if any(k in text for k in ("尽快", "马上", "立刻", "越快", "ASAP")):
        return 0.95
    m = re.search(r"(20\d{2})", text)
    if m:
        years_ahead = int(m.group(1)) - ref_year
        if years_ahead <= 0:
            return 0.9
        if years_ahead == 1:
            return 0.75
        if years_ahead == 2:
            return 0.5
        return 0.3
    if "今年" in text:
        return 0.9
    if "明年" in text:
        return 0.75
    return 0.5


def _timeline_time_sensitivity(timeline: Any, ref_year: int) -> float | None:
    text = _text_of(timeline)
    if not text:
        return None
    if any(k in text for k in ("尽快", "时间成本", "一年制", "短期", "越快", "尽快")):
        return 0.8
    m = re.search(r"(20\d{2})", text)
    if m:
        years_ahead = int(m.group(1)) - ref_year
        if years_ahead <= 1:
            return 0.7
        if years_ahead == 2:
            return 0.5
        return 0.4
    return 0.5


def _ielts_score(value: Any) -> float | None:
    v = _as_number(value)
    if v is None:
        return None
    if v >= 7:
        return 0.85
    if v >= 6:
        return 0.7
    if v >= 5:
        return 0.5
    return 0.35


def _toefl_score(value: Any) -> float | None:
    v = _as_number(value)
    if v is None:
        return None
    if v >= 100:
        return 0.85
    if v >= 80:
        return 0.7
    if v >= 60:
        return 0.5
    return 0.35


def _language_ability_score(value: Any) -> float | None:
    text = _text_of(value)
    if not text:
        return None
    m = re.search(r"雅思\s*(\d(?:\.\d)?)", text)
    if m:
        return _ielts_score(float(m.group(1)))
    m = re.search(r"托福\s*(\d{2,3})", text)
    if m:
        return _toefl_score(int(m.group(1)))
    if any(k in text for k in ("良好", "流利", "优秀", "六级")):
        return 0.6
    if any(k in text for k in ("中等", "一般")):
        return 0.5
    if any(k in text for k in ("薄弱", "较差", "零基础")):
        return 0.25
    if "基础" in text:
        return 0.3
    return 0.45


def _language_potential_score(value: Any) -> float | None:
    text = _text_of(value)
    if not text:
        return None
    if any(k in text for k in ("良好", "流利", "六级", "优秀")):
        return 0.75
    if any(k in text for k in ("中等", "一般")):
        return 0.5
    if any(k in text for k in ("薄弱", "基础")):
        return 0.35
    if "零基础" in text:
        return 0.25
    if any(k in text for k in ("潜力", "愿意", "学习能力", "兴趣")):
        return 0.6
    return 0.4


def _german_level_score(value: Any) -> float | None:
    mapping = {
        "A1": 0.3,
        "A2": 0.4,
        "B1": 0.6,
        "B2": 0.75,
        "C1": 0.85,
        "C2": 0.9,
    }
    return mapping.get(str(value).upper())


def derive_dimensions(
    field_state: dict[str, dict],
    llm_dimensions: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
    warnings: list[dict] | None = None,
) -> dict[str, dict]:
    """由字段状态 + 可选 LLM 维度分推导 14 维画像分（0-1）。"""
    now = _now_utc(now)
    ref_year = now.year
    if warnings is None:
        warnings = []
    signals: dict[str, list[dict]] = {key: [] for key in DIMENSION_KEYS}

    def add(field: str, dimension: str, score: float, *, rule_factor: float = 0.95) -> None:
        state = field_state.get(field)
        if state is None:
            return
        signals[dimension].append({
            "source": f"rule:{field}",
            "score": _round(_clamp(score)),
            "confidence": _round(_clamp(state["confidence"] * rule_factor)),
        })

    # abroad_intent
    if "intended_country" in field_state:
        country = field_state["intended_country"]["value"]
        add("intended_country", "abroad_intent", 0.85 if country != "其他" else 0.5)
    if "core_demand" in field_state:
        demand_text = _text_of(field_state["core_demand"]["value"])
        if any(k in demand_text for k in ("留学", "出国", "海外", "移民", "永居")):
            add("core_demand", "abroad_intent", 1.0)
    if "target_project" in field_state:
        add("target_project", "abroad_intent", 0.9)

    # economic_base
    if "annual_income_range" in field_state:
        score = _income_score(field_state["annual_income_range"]["value"])
        if score is not None:
            add("annual_income_range", "economic_base", score)
    if "budget" in field_state:
        score = _budget_score(field_state["budget"]["value"])
        if score is not None:
            add("budget", "economic_base", score)

    # urgency
    if "timeline" in field_state:
        score = _timeline_urgency(field_state["timeline"]["value"], ref_year)
        if score is not None:
            add("timeline", "urgency", score)

    # degree_upgrade
    if "core_demand" in field_state:
        demand_text = _text_of(field_state["core_demand"]["value"])
        score = 1.0 if any(
            k in demand_text
            for k in ("升学", "学历提升", "提升学历", "升硕", "升本", "专升本", "本升硕")
        ) else 0.0
        add("core_demand", "degree_upgrade", score)

    # employment_demand
    if "core_demand" in field_state:
        demand_text = _text_of(field_state["core_demand"]["value"])
        score = 1.0 if any(
            k in demand_text for k in ("就业", "工作", "保就业", "就业安置")
        ) else 0.0
        add("core_demand", "employment_demand", score)

    # time_sensitivity
    if "timeline" in field_state:
        score = _timeline_time_sensitivity(field_state["timeline"]["value"], ref_year)
        if score is not None:
            add("timeline", "time_sensitivity", score)

    # english_ability
    if "ielts" in field_state:
        score = _ielts_score(field_state["ielts"]["value"])
        if score is not None:
            add("ielts", "english_ability", score)
    if "toefl" in field_state:
        score = _toefl_score(field_state["toefl"]["value"])
        if score is not None:
            add("toefl", "english_ability", score)
    if "language_ability" in field_state:
        score = _language_ability_score(field_state["language_ability"]["value"])
        if score is not None:
            add("language_ability", "english_ability", score)
    if "language_scores" in field_state and "language_ability" not in field_state:
        score = _language_ability_score(field_state["language_scores"]["value"])
        if score is not None:
            add("language_scores", "english_ability", score)

    # migration_intent
    if "core_demand" in field_state:
        demand_text = _text_of(field_state["core_demand"]["value"])
        score = 1.0 if any(
            k in demand_text for k in ("移民", "永居", "定居", "长期工作")
        ) else 0.0
        add("core_demand", "migration_intent", score)
    if "profile_summary" in field_state:
        summary = _text_of(field_state["profile_summary"]["value"])
        if any(k in summary for k in ("移民", "永居", "定居")):
            add("profile_summary", "migration_intent", 0.85)

    # language_potential
    if "language_ability" in field_state:
        score = _language_potential_score(field_state["language_ability"]["value"])
        if score is not None:
            add("language_ability", "language_potential", score)
    if "german_level" in field_state:
        score = _german_level_score(field_state["german_level"]["value"])
        if score is not None:
            add("german_level", "language_potential", score)

    # LLM 维度分（所有维度都可以给，置信度 ×0.8）
    for key, raw in (llm_dimensions or {}).items():
        if key not in DIMENSION_BY_KEY:
            warnings.append({
                "code": "llm_dimension_unknown",
                "fields": [],
                "severity": "warning",
                "message": f"LLM 返回了未知维度 {key}，已忽略",
            })
            continue
        if hasattr(raw, "model_dump"):
            raw = raw.model_dump()
        if isinstance(raw, dict):
            score_val = raw.get("score")
            conf_val = raw.get("confidence", 0.5)
        else:
            score_val = raw
            conf_val = 0.5
        score_num = _as_number(score_val)
        conf_num = _as_number(conf_val)
        if score_num is None or conf_num is None:
            warnings.append({
                "code": "llm_dimension_invalid",
                "fields": [],
                "severity": "warning",
                "message": f"LLM 维度 {key} 分值非法，已忽略",
            })
            continue
        signals[key].append({
            "source": "llm",
            "score": _round(_clamp(score_num)),
            "confidence": _round(_clamp(conf_num) * 0.8),
        })

    dimensions = {key: _merge_signals(key, signals[key]) for key in DIMENSION_KEYS}
    return dimensions


def _merge_signals(key: str, signals: list[dict]) -> dict:
    meta = DIMENSION_BY_KEY[key]
    base = {
        "key": key,
        "name": meta["name"],
        "question": meta["question"],
        "derivation": meta["derivation"],
        "volatile": meta["volatile"],
        "score": None,
        "confidence": None,
        "sources": [],
        "conflict": False,
    }
    if not signals:
        return base

    ordered = sorted(signals, key=lambda s: s["confidence"], reverse=True)
    scores = [s["score"] for s in ordered]
    spread = max(scores) - min(scores)
    if len(ordered) == 1:
        score = ordered[0]["score"]
        confidence = min(0.98, ordered[0]["confidence"])
        conflict = False
    elif spread <= 0.15:
        total_conf = sum(s["confidence"] for s in ordered)
        if total_conf > 0:
            score = sum(s["score"] * s["confidence"] for s in ordered) / total_conf
        else:
            score = sum(scores) / len(scores)
        confidence = min(0.98, max(s["confidence"] for s in ordered) + 0.05)
        conflict = False
    else:
        primary, second = ordered[0], ordered[1]
        denom = primary["confidence"] + second["confidence"]
        ratio = second["confidence"] / denom if denom > 0 else 0.0
        score = primary["score"]
        confidence = primary["confidence"] * (1.0 - 0.5 * ratio)
        conflict = True

    base.update({
        "score": _round(_clamp(score)),
        "confidence": _round(_clamp(confidence)),
        "sources": ordered,
        "conflict": conflict,
    })
    return base


# ---------------------------------------------------------------------------
# 规则校验
# ---------------------------------------------------------------------------
def validate_rule_content(rule_content: Any) -> list[str]:
    """校验规则 JSON 结构；返回错误列表（空列表表示通过）。"""
    errors: list[str] = []
    if not isinstance(rule_content, dict):
        return ["rule_content 必须是 JSON 对象"]
    schema_version = rule_content.get("schema_version")
    if schema_version not in (1, 2):
        errors.append("schema_version 必须为 1 或 2")
    if not str(rule_content.get("product_line") or "").strip():
        errors.append("product_line 不能为空")
    tracks = rule_content.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        errors.append("tracks 必须是非空数组")
        return errors
    for i, track in enumerate(tracks):
        if not isinstance(track, dict):
            errors.append(f"tracks[{i}] 必须是对象")
            continue
        if not str(track.get("id") or "").strip():
            errors.append(f"tracks[{i}].id 不能为空")
        if not str(track.get("name") or "").strip():
            errors.append(f"tracks[{i}].name 不能为空")
        conditions = track.get("conditions")
        if not isinstance(conditions, list) or not conditions:
            errors.append(f"tracks[{i}].conditions 必须是非空数组")
            continue
        for j, cond in enumerate(conditions):
            prefix = f"tracks[{i}].conditions[{j}]"
            if not isinstance(cond, dict):
                errors.append(f"{prefix} 必须是对象")
                continue
            if not str(cond.get("field") or "").strip():
                errors.append(f"{prefix}.field 不能为空")
            op = cond.get("op")
            if op not in SUPPORTED_OPS:
                errors.append(f"{prefix}.op 必须是 {sorted(SUPPORTED_OPS)} 之一")
                continue
            expected = cond.get("value")
            if op == "between":
                if not isinstance(expected, (list, tuple)) or len(expected) != 2:
                    errors.append(f"{prefix}.value 在 between 下必须是 [min, max]")
                else:
                    lo, hi = _as_number(expected[0]), _as_number(expected[1])
                    if lo is None or hi is None:
                        errors.append(f"{prefix}.value 在 between 下必须是数字")
                    elif lo > hi:
                        errors.append(f"{prefix}.value 在 between 下 min 不能大于 max")
            elif op == "in":
                if not isinstance(expected, (list, tuple)) or not expected:
                    errors.append(f"{prefix}.value 在 in 下必须是非空数组")
            elif op in ("gte", "lte"):
                if _as_number(expected) is None:
                    errors.append(f"{prefix}.value 在 {op} 下必须是数字")
    return errors


def validate_score_model(score_model: Any) -> list[str]:
    errors: list[str] = []
    if score_model is None:
        return errors
    if not isinstance(score_model, dict):
        return ["score_model 必须是对象"]
    dims = score_model.get("dimensions")
    if not isinstance(dims, list) or not dims:
        errors.append("score_model.dimensions 必须是非空数组")
    else:
        seen: set[str] = set()
        total = 0.0
        for i, item in enumerate(dims):
            if not isinstance(item, dict):
                errors.append(f"score_model.dimensions[{i}] 必须是对象")
                continue
            key = item.get("key")
            if key not in DIMENSION_BY_KEY:
                errors.append(f"score_model.dimensions[{i}].key 是未知维度：{key}")
            elif key in seen:
                errors.append(f"score_model.dimensions[{i}].key 重复：{key}")
            else:
                seen.add(key)
            weight = _as_number(item.get("weight"))
            if weight is None or weight <= 0:
                errors.append(f"score_model.dimensions[{i}].weight 必须是正数")
            else:
                total += weight
        if total <= 0:
            errors.append("score_model.dimensions 权重总和必须大于 0")
    for key in ("min_coverage", "confidence_floor"):
        if key in score_model and score_model[key] is not None:
            value = _as_number(score_model[key])
            if value is None or not (0 <= value <= 1):
                errors.append(f"score_model.{key} 必须在 0-1 之间")
    thresholds = score_model.get("tier_thresholds")
    if thresholds is not None:
        if not isinstance(thresholds, dict):
            errors.append("score_model.tier_thresholds 必须是对象")
        else:
            high = _as_number(thresholds.get("high"))
            medium = _as_number(thresholds.get("medium"))
            if high is None or medium is None:
                errors.append("score_model.tier_thresholds 需要数字 high/medium")
            elif medium > high:
                errors.append("score_model.tier_thresholds.medium 不能大于 high")
    return errors


# ---------------------------------------------------------------------------
# 硬门槛（四态）
# ---------------------------------------------------------------------------
def _eval_condition(cond: dict, actual: Any) -> tuple[bool, str]:
    op = cond.get("op")
    expected = cond.get("value")
    field = cond.get("field")
    if op == "eq":
        ok = _values_equal(actual, expected)
    elif op == "in":
        values = expected if isinstance(expected, (list, tuple)) else [expected]
        if isinstance(actual, (list, tuple)):
            ok = any(_values_equal(item, v) for item in actual for v in values)
        else:
            ok = any(_values_equal(actual, v) for v in values)
    elif op == "between":
        lo, hi = _as_number(expected[0]), _as_number(expected[1])
        number = _as_number(actual)
        ok = number is not None and lo is not None and hi is not None and lo <= number <= hi
    elif op == "gte":
        number, bound = _as_number(actual), _as_number(expected)
        ok = number is not None and bound is not None and number >= bound
    elif op == "lte":
        number, bound = _as_number(actual), _as_number(expected)
        ok = number is not None and bound is not None and number <= bound
    else:
        ok = False
    if ok:
        return True, ""
    return False, f"{field} 当前为 {actual!r}，不满足 {op} {expected!r}"


def _eval_track(track: dict, field_state: dict[str, dict]) -> dict:
    conditions_out: list[dict] = []
    missing: list[str] = []
    any_failed = False
    for cond in track.get("conditions") or []:
        field = str(cond.get("field") or "")
        state = field_state.get(field)
        if state is None or state.get("value") is None:
            status = "unknown"
            message = f"{field} 缺失"
            if field and field not in missing:
                missing.append(field)
        else:
            ok, message = _eval_condition(cond, state["value"])
            status = "pass" if ok else "failed"
            if not ok:
                any_failed = True
        conditions_out.append({
            "field": field,
            "op": cond.get("op"),
            "value": cond.get("value"),
            "status": status,
            "message": message,
        })
    if any_failed:
        track_status = "failed"
    elif missing:
        track_status = "pending"
    else:
        track_status = "matched"
    return {
        "id": track.get("id"),
        "name": track.get("name"),
        "sub_projects": track.get("sub_projects") or [],
        "status": track_status,
        "conditions": conditions_out,
        "missing_fields": missing,
    }


def evaluate_eligibility(rule_content: Any, field_state: dict[str, dict]) -> dict:
    """产品硬门槛：matched / needs_info / not_matched / unknown。"""
    unknown = {
        "eligibility": "unknown",
        "label": ELIGIBILITY_LABELS["unknown"],
        "tracks": [],
        "missing_fields": [],
        "reasons": [],
        "rule_errors": [],
    }
    if not isinstance(rule_content, dict):
        unknown["reasons"] = ["规则内容不是 JSON 对象，需人工复核"]
        unknown["rule_errors"] = ["rule_content 必须是 JSON 对象"]
        return unknown
    if "schema_version" not in rule_content and "tracks" not in rule_content:
        unknown["reasons"] = ["旧版扁平规则（无 schema_version/tracks），无法自动判定，需人工复核"]
        return unknown
    errors = validate_rule_content(rule_content)
    if errors:
        unknown["reasons"] = ["规则格式不支持：" + "；".join(errors[:3])]
        unknown["rule_errors"] = errors
        return unknown

    tracks_out = [_eval_track(t, field_state) for t in rule_content.get("tracks") or []]
    matched = [t for t in tracks_out if t["status"] == "matched"]
    pending = [t for t in tracks_out if t["status"] == "pending"]
    if matched:
        return {
            "eligibility": "matched",
            "label": ELIGIBILITY_LABELS["matched"],
            "tracks": tracks_out,
            "missing_fields": [],
            "reasons": ["命中通道：" + "、".join(str(t["name"]) for t in matched)],
            "rule_errors": [],
        }
    if pending:
        missing: list[str] = []
        for track in pending:
            for field in track["missing_fields"]:
                if field not in missing:
                    missing.append(field)
        return {
            "eligibility": "needs_info",
            "label": ELIGIBILITY_LABELS["needs_info"],
            "tracks": tracks_out,
            "missing_fields": missing,
            "reasons": ["待补充字段：" + "、".join(missing)],
            "rule_errors": [],
        }
    return {
        "eligibility": "not_matched",
        "label": ELIGIBILITY_LABELS["not_matched"],
        "tracks": tracks_out,
        "missing_fields": [],
        "reasons": ["所有通道硬条件均未通过"],
        "rule_errors": [],
    }


# ---------------------------------------------------------------------------
# 适配分
# ---------------------------------------------------------------------------
def resolve_score_model(rule_content: Any, product_line: str) -> dict | None:
    score_model = None
    source = "rule"
    if isinstance(rule_content, dict) and isinstance(rule_content.get("score_model"), dict):
        score_model = rule_content.get("score_model")
    else:
        score_model = PRODUCT_SCORE_MODELS.get(product_line)
        source = "default"
    if not isinstance(score_model, dict):
        return None
    dims: list[dict] = []
    for item in score_model.get("dimensions") or []:
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        weight = _as_number(item.get("weight"))
        if key not in DIMENSION_BY_KEY or weight is None or weight <= 0:
            continue
        dims.append({"key": key, "weight": weight})
    if not dims:
        return None
    total = sum(d["weight"] for d in dims)
    for dim in dims:
        dim["weight"] = dim["weight"] / total
    thresholds = dict(DEFAULT_TIER_THRESHOLDS)
    raw_thresholds = score_model.get("tier_thresholds")
    if isinstance(raw_thresholds, dict):
        high = _as_number(raw_thresholds.get("high"))
        medium = _as_number(raw_thresholds.get("medium"))
        if high is not None:
            thresholds["high"] = high
        if medium is not None:
            thresholds["medium"] = medium

    def _unit(value: Any, default: float) -> float:
        num = _as_number(value)
        if num is None:
            return default
        return _clamp(num)

    return {
        "dimensions": dims,
        "min_coverage": _unit(score_model.get("min_coverage"), 0.5),
        "confidence_floor": _unit(score_model.get("confidence_floor"), 0.6),
        "tier_thresholds": thresholds,
        "source": source,
    }


def evaluate_product(
    rule: dict,
    field_state: dict[str, dict],
    dimensions: dict[str, dict],
    *,
    stage: str = "potential",
) -> dict:
    rule_content = rule.get("rule_content") or {}
    product_line = rule.get("product_line") or (
        rule_content.get("product_line") if isinstance(rule_content, dict) else None
    ) or ""
    eligibility = evaluate_eligibility(rule_content, field_state)
    score_model = resolve_score_model(rule_content, product_line)

    def base_entry() -> dict:
        return {
            "product_line": product_line,
            "rule_id": rule.get("id"),
            "rule_name": rule.get("rule_name") or (
                rule_content.get("rule_name") if isinstance(rule_content, dict) else None
            ),
            "rule_version": rule.get("rule_version") or (
                rule_content.get("rule_version") if isinstance(rule_content, dict) else None
            ),
            "stage": stage,
            "eligibility": eligibility["eligibility"],
            "eligibility_label": eligibility["label"],
            "fit_score": None,
            "coverage": 0.0,
            "fit_confidence": 0.0,
            "tier": None,
            "tier_label": None,
            "dimensions": [],
            "missing_dimensions": [],
            "missing_fields": eligibility["missing_fields"],
            "tracks": eligibility["tracks"],
            "next_questions": [],
            "reasons": list(eligibility["reasons"]),
            "rule_errors": eligibility.get("rule_errors") or [],
            "score_model_source": score_model["source"] if score_model else None,
        }

    entry = base_entry()
    if score_model is None:
        if eligibility["eligibility"] == "matched":
            entry["reasons"].append("规则未配置 score_model 且无产品默认权重，无法计算适配分")
        entry["tier"] = (
            eligibility["eligibility"]
            if eligibility["eligibility"] in ("needs_info", "not_matched", "unknown")
            else "unknown"
        )
        entry["tier_label"] = TIER_LABELS.get(entry["tier"], TIER_LABELS["unknown"])
        return entry

    dims_out: list[dict] = []
    missing_dims: list[str] = []
    covered_weight = 0.0
    weighted_sum = 0.0
    fit_confidence = 0.0
    for dim in score_model["dimensions"]:
        key = dim["key"]
        weight = dim["weight"]
        dim_state = dimensions.get(key) or {}
        score = dim_state.get("score")
        confidence = dim_state.get("confidence")
        item = {
            "key": key,
            "name": DIMENSION_BY_KEY[key]["name"],
            "weight": _round(weight, 4),
            "score": score,
            "confidence": confidence,
            "sources": dim_state.get("sources") or [],
            "conflict": bool(dim_state.get("conflict")),
            "contribution": None,
        }
        if score is not None and confidence is not None:
            covered_weight += weight
            weighted_sum += weight * score
            fit_confidence += weight * confidence
            item["contribution"] = _round(100.0 * weight * score, 2)
        else:
            missing_dims.append(key)
        dims_out.append(item)

    coverage = _round(min(1.0, covered_weight))
    fit_confidence = _round(min(1.0, fit_confidence))
    fit_score = None
    if eligibility["eligibility"] == "matched" and covered_weight > 0:
        fit_score = _round(100.0 * weighted_sum / covered_weight, 2)

    entry.update({
        "dimensions": dims_out,
        "missing_dimensions": missing_dims,
        "coverage": coverage,
        "fit_confidence": fit_confidence,
        "fit_score": fit_score,
    })

    thresholds = score_model["tier_thresholds"]
    if eligibility["eligibility"] == "matched":
        if covered_weight < score_model["min_coverage"] - 1e-9:
            tier = "insufficient"
            reason = (
                f"画像覆盖不足（{coverage:.0%} < {score_model['min_coverage']:.0%}），先补信息"
            )
        elif fit_confidence < score_model["confidence_floor"] - 1e-9:
            tier = "review"
            reason = (
                f"适配置信度不足（{fit_confidence:.0%} < {score_model['confidence_floor']:.0%}），待复核"
            )
        elif fit_score is not None and fit_score >= thresholds["high"]:
            tier = "high"
            reason = f"适配分 {fit_score}（覆盖 {coverage:.0%}，置信 {fit_confidence:.0%}）"
        elif fit_score is not None and fit_score >= thresholds["medium"]:
            tier = "medium"
            reason = f"适配分 {fit_score}（覆盖 {coverage:.0%}，置信 {fit_confidence:.0%}）"
        else:
            tier = "low"
            reason = f"适配分 {fit_score}（覆盖 {coverage:.0%}，置信 {fit_confidence:.0%}）"
        entry["reasons"].append(reason)
    else:
        tier = eligibility["eligibility"]
    entry["tier"] = tier
    entry["tier_label"] = TIER_LABELS.get(tier, TIER_LABELS["unknown"])

    # 下一步最值得问的问题：权重 × (1 - 置信度) 降序取前 3
    candidates: list[tuple[float, str, str]] = []
    for dim in score_model["dimensions"]:
        key = dim["key"]
        dim_state = dimensions.get(key) or {}
        confidence = dim_state.get("confidence") or 0.0
        gain = dim["weight"] * (1.0 - confidence)
        if gain > 0:
            meta = DIMENSION_BY_KEY[key]
            candidates.append((gain, key, meta["question"]))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    entry["next_questions"] = [q for _, _, q in candidates[:3]]
    return entry


def _unknown_product(product_line: str, reason: str, stage: str) -> dict:
    return {
        "product_line": product_line,
        "rule_id": None,
        "rule_name": None,
        "rule_version": None,
        "stage": stage,
        "eligibility": "unknown",
        "eligibility_label": ELIGIBILITY_LABELS["unknown"],
        "fit_score": None,
        "coverage": 0.0,
        "fit_confidence": 0.0,
        "tier": "unknown",
        "tier_label": TIER_LABELS["unknown"],
        "dimensions": [],
        "missing_dimensions": [],
        "missing_fields": [],
        "tracks": [],
        "next_questions": [],
        "reasons": [reason],
        "rule_errors": [],
        "score_model_source": None,
    }


# ---------------------------------------------------------------------------
# 总入口
# ---------------------------------------------------------------------------
def evaluate_profile(
    *,
    fields: dict[str, Any] | None = None,
    evidence: list[Any] | None = None,
    llm_dimensions: dict[str, Any] | None = None,
    source_type: str = "agent_chat",
    stage: str = "potential",
    rules: list[dict] | None = None,
    product_lines: list[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """画像 + 产品评估总入口。rules 为已从 profile_rule 表读出的启用规则列表。"""
    if stage not in ("potential", "formal"):
        raise ValueError("stage 必须是 potential 或 formal")
    if source_type not in SOURCE_PRIORS:
        raise ValueError(f"未知 source_type：{source_type}")
    now = _now_utc(now)
    field_result = compute_field_states(
        fields, evidence, source_type=source_type, now=now
    )
    field_state = field_result["fields"]
    dimensions = derive_dimensions(
        field_state, llm_dimensions, now=now, warnings=field_result["warnings"]
    )

    rules = list(rules or [])
    by_line: dict[str, list[dict]] = {}
    for rule in rules:
        content = rule.get("rule_content") or {}
        line = rule.get("product_line") or (
            content.get("product_line") if isinstance(content, dict) else None
        ) or ""
        by_line.setdefault(line, []).append(rule)

    if product_lines is None:
        lines = sorted(by_line.keys())
    else:
        lines = []
        for line in product_lines:
            if line not in lines:
                lines.append(line)

    products: list[dict] = []
    for line in lines:
        line_rules = by_line.get(line) or []
        if not line_rules:
            products.append(_unknown_product(line, f"未找到启用规则：{line}", stage))
        elif len(line_rules) > 1:
            products.append(
                _unknown_product(
                    line,
                    f"产品线 {line} 存在 {len(line_rules)} 条启用规则，无法自动判定，需人工复核",
                    stage,
                )
            )
        else:
            products.append(evaluate_product(line_rules[0], field_state, dimensions, stage=stage))

    return {
        "stage": stage,
        "evaluated_at": now.isoformat(),
        "catalog_version": DIMENSION_CATALOG_VERSION,
        "field_catalog_version": FIELD_CATALOG_VERSION,
        "prior_version": PRIOR_VERSION,
        "portrait_confidence": field_result["portrait_confidence"],
        "fields": field_state,
        "warnings": field_result["warnings"],
        "dimensions": [dimensions[key] for key in DIMENSION_KEYS],
        "products": products,
    }
