"""M5-03 / M5-05 / M5-01 / M5-04 的取数接口与 Dify 输入装配（只读）。

每个接口返回 ``date_range``、``sql_stats`` 和对应业务材料，全部为字符串，
可直接映射为 Dify 工作流开始节点的 paragraph 变量。数字主口径来自 M5-08
注册表；明细材料只读源表，并在离开本模块前做脱敏/匿名化。
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from config import Settings
from db import db_cursor
from services.org_service import mask_contact_info
from services.report_permissions import Actor, MANAGER_REPORT_TYPES
from services.report_input_service import _json_list
from services.report_registry import (
    context_public,
    evaluate_with_cursor,
    metric_keys_for_type,
    period_context,
)
from services.report_service import ReportServiceError, _coerce_day

CODE_FORBIDDEN = 4003
PSYCH_LEADER_DEPARTMENT = "学生心理关怀中心"
WEEKLY_RISK_PLACEHOLDERS = {
    "", "无重大风险", "无风险", "无", "无异常", "正常", "none", "n/a", "na", "null", "-",
}
WEEKLY_RISK_PLACEHOLDERS_EN = {"none", "n/a", "na", "null"}

WEEKLY_STATS_KEYS = tuple(metric_keys_for_type("weekly_summary"))
COMPLAINT_STATS_KEYS = tuple(metric_keys_for_type("complaint_weekly"))
CUSTOMER_STATS_KEYS = tuple(metric_keys_for_type("customer_ops"))
PSYCH_STATS_KEYS = tuple(metric_keys_for_type("psych_weekly"))


def require_ext_input_access(actor: Actor, report_type: str) -> None:
    """M5 输入材料权限：经营/投诉/周报给管理员和经理；心理材料额外允许心理班主任。"""
    if actor.is_admin:
        return
    if report_type in MANAGER_REPORT_TYPES and actor.is_manager:
        return
    if (
        report_type == "psych_weekly"
        and actor.role_code == "team_leader"
        and actor.department == PSYCH_LEADER_DEPARTMENT
    ):
        return
    raise ReportServiceError(CODE_FORBIDDEN, "当前账号无权访问该类报告材料")


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_json_default)


def _scalar(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _fetchall(cur: Any, sql: str, params: Any = None) -> list[dict[str, Any]]:
    cur.execute(sql, params)
    return [dict(row) for row in (cur.fetchall() or [])]


def _metric_values(evaluation: dict[str, Any]) -> dict[str, Any]:
    return {
        item["metric_key"]: _scalar(item["value"])
        for item in evaluation["metrics"]
    }


def _period_label(period: dict[str, Any]) -> str:
    return f"{period['start_date']}~{period['end_date']}"


def _period_brief(period: dict[str, Any]) -> dict[str, Any]:
    return {
        "report_type": period["report_type"],
        "report_date": period["report_date"],
        "window_type": period["window_type"],
        "start_date": period["start_date"],
        "end_date": period["end_date"],
        "comparison_start_date": period["prev_start_date"],
        "comparison_end_date": period["prev_end_date"],
    }


def _mask_text(value: Any, limit: int = 500) -> str:
    if value is None:
        return ""
    text = mask_contact_info(str(value)) or ""
    text = " ".join(text.split())
    if len(text) > limit:
        return text[:limit] + "…"
    return text


def _text_list(value: Any) -> list[str]:
    return [str(item).strip() for item in _json_list(value) if str(item).strip()]


def _unknown_or_placeholder(value: str) -> bool:
    return value.strip().lower() in WEEKLY_RISK_PLACEHOLDERS_EN or value.strip() in WEEKLY_RISK_PLACEHOLDERS


def _pseudonym(student_id: Any, salt: str) -> str:
    raw = f"{salt}:{student_id}".encode("utf-8")
    return "匿名-" + hashlib.sha256(raw).hexdigest()[:8]


def _now_iso() -> str:
    # Runtime timestamps are metadata only; the report period is determined by report_date.
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ===========================================================================
# M5-03 员工日报周汇总
# ===========================================================================

WEEKLY_REPORTS_SQL = """
SELECT
    r.id AS report_id,
    r.employee_id,
    u.real_name AS employee_name,
    u.department,
    r.report_date,
    r.create_time AS submitted_at,
    r.content,
    r.key_progress,
    r.risks,
    r.next_plan
FROM employee_daily_report AS r
INNER JOIN sys_user AS u ON u.id = r.employee_id
INNER JOIN sys_organization AS o
  ON o.org_name = u.department
 AND o.status = 1
WHERE r.report_date BETWEEN %s AND %s
  AND r.status = 'submitted'
  AND u.user_type = 'employee'
  AND u.status = 'normal'
ORDER BY r.employee_id ASC, r.report_date ASC, r.id ASC
""".strip()


def _weekly_report_item(row: dict[str, Any]) -> dict[str, Any]:
    day = _coerce_day(row["report_date"])
    created = row.get("submitted_at")
    progress = _text_list(row.get("key_progress"))
    risks = [item for item in _text_list(row.get("risks")) if not _unknown_or_placeholder(item)]
    content = _mask_text(row.get("content"), 400)
    completed = _mask_text("；".join(progress), 600) if progress else content
    submitted_at = created.strftime("%Y-%m-%d %H:%M:%S") if isinstance(created, datetime) else str(created or "")
    return {
        "employee_name": row.get("employee_name") or "",
        "department": row.get("department") or "",
        "report_date": day.isoformat(),
        "submitted_at": submitted_at,
        "completed_today": completed,
        "risks": [_mask_text(item, 300) for item in risks],
        "tomorrow_plan": _mask_text(row.get("next_plan"), 500),
        "is_supplement": bool(isinstance(created, datetime) and created.date() > day),
    }


def get_m5_03_input(settings: Settings, report_date: date | str) -> dict[str, str]:
    day = _coerce_day(report_date)
    period = period_context("weekly_summary", day)
    with db_cursor(settings) as cur:
        evaluation = evaluate_with_cursor(cur, "weekly_summary", day)
        rows = _fetchall(cur, WEEKLY_REPORTS_SQL, (period["start_date"], period["end_date"]))
    stats = _metric_values(evaluation)
    start = period["start_date"]
    end = period["end_date"]
    active_weekly = int(stats["weekly_due_count"] or 0)
    if active_weekly % 7 != 0:
        raise RuntimeError("M5-03 口径不一致：weekly_due_count 不能被 7 整除")
    active_count = active_weekly // 7
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    daily = {
        d.isoformat(): {
            "date": d.isoformat(), "due_count": active_count, "submitted_count": 0,
            "supplement_count": 0, "risk_item_count": 0, "risk_report_count": 0,
        }
        for d in days
    }
    employees: dict[int, dict[str, Any]] = {}
    materials: list[dict[str, Any]] = []
    total_risk_items = 0
    total_supplement = 0
    for row in rows:
        item = _weekly_report_item(row)
        materials.append(item)
        d_key = item["report_date"]
        if d_key not in daily:
            raise RuntimeError("M5-03 口径不一致：日报日期超出统计周")
        daily[d_key]["submitted_count"] += 1
        if item["is_supplement"]:
            daily[d_key]["supplement_count"] += 1
            total_supplement += 1
        real_risk_count = len(item["risks"])
        daily[d_key]["risk_item_count"] += real_risk_count
        if real_risk_count:
            daily[d_key]["risk_report_count"] += 1
        total_risk_items += real_risk_count
        employee_id = int(row["employee_id"])
        emp = employees.setdefault(
            employee_id,
            {
                "employee_id": employee_id,
                "employee_name": item["employee_name"],
                "department": item["department"],
                "submitted_days": 0, "supplement_days": 0, "risk_item_count": 0,
            },
        )
        emp["submitted_days"] += 1
        if item["is_supplement"]:
            emp["supplement_days"] += 1
        emp["risk_item_count"] += real_risk_count
    daily_trend: list[dict[str, Any]] = []
    for d in days:
        entry = daily[d.isoformat()]
        entry["unsubmitted_count"] = max(active_count - entry["submitted_count"], 0)
        entry["submission_rate"] = (
            round(entry["submitted_count"] * 100.0 / active_count, 2) if active_count else 0.0
        )
        daily_trend.append(entry)
    if len(materials) != int(stats["weekly_submitted_count"]):
        raise RuntimeError("M5-03 输入口径不一致：日报明细条数与 weekly_submitted_count 不一致")
    if total_supplement != int(stats["weekly_supplement_count"]):
        raise RuntimeError("M5-03 输入口径不一致：补交条数与 weekly_supplement_count 不一致")
    if len(employees) != int(stats["weekly_reporting_employee_count"]):
        raise RuntimeError("M5-03 输入口径不一致：有日报员工数与 weekly_reporting_employee_count 不一致")
    if total_risk_items != int(stats["weekly_risk_item_count"]):
        raise RuntimeError("M5-03 输入口径不一致：有效风险条数与 weekly_risk_item_count 不一致")
    stats.update(
        {
            "period": _period_brief(period),
            "daily_trend": daily_trend,
            "employee_weekly_counts": sorted(employees.values(), key=lambda x: x["employee_id"]),
            "materials_note": "reports_json 为本周应交在职员工的已提交日报逐条精简材料；风险列表已剔除占位词；未提交名单不由本表推断。",
        }
    )
    return {
        "date_range": _period_label(period),
        "sql_stats": _dumps(stats),
        "reports_json": _dumps(materials),
    }


# ===========================================================================
# M5-05 投诉周报
# ===========================================================================

COMPLAINT_PERIOD_SQL = """
SELECT
    t.id AS ticket_id, t.student_id, t.category, t.title, t.content, t.detail,
    t.status, t.priority, t.satisfaction, t.solution, t.create_time, t.update_time,
    ROUND(TIMESTAMPDIFF(SECOND, t.create_time, %(end_at)s) / 3600.0, 1) AS age_hours_at_period_end
FROM student_feedback_ticket AS t
WHERE t.ticket_type = 'complaint'
  AND t.create_time >= %(start_at)s
  AND t.create_time < %(end_at)s
ORDER BY t.create_time ASC, t.id ASC
""".strip()

COMPLAINT_OPEN_SQL = """
SELECT
    t.id AS ticket_id, t.student_id, t.category, t.title, t.content, t.detail,
    t.status, t.priority, t.satisfaction, t.solution, t.create_time, t.update_time,
    ROUND(TIMESTAMPDIFF(SECOND, t.create_time, %(end_at)s) / 3600.0, 1) AS age_hours_at_period_end
FROM student_feedback_ticket AS t
WHERE t.ticket_type = 'complaint'
  AND t.status IN ('pending', 'processing')
  AND t.create_time < %(end_at)s
ORDER BY t.create_time ASC, t.id ASC
""".strip()


def _complaint_item(row: dict[str, Any], period: dict[str, Any], salt: str) -> dict[str, Any]:
    status = row.get("status")
    created = row.get("create_time")
    age = row.get("age_hours_at_period_end")
    age = float(age) if age is not None else None
    return {
        "ticket_ref": f"#T{int(row['ticket_id'])}",
        "student_ref": _pseudonym(row.get("student_id"), salt),
        "category": _mask_text(row.get("category"), 64),
        "title": _mask_text(row.get("title"), 160),
        "content": _mask_text(row.get("content"), 500),
        "detail": _mask_text(row.get("detail"), 700),
        "status": status,
        "priority": row.get("priority"),
        "satisfaction": int(row["satisfaction"]) if row.get("satisfaction") is not None else None,
        "solution": _mask_text(row.get("solution"), 600),
        "created_at": row.get("create_time").strftime("%Y-%m-%d %H:%M:%S") if isinstance(created, datetime) else str(created or ""),
        "updated_at": row.get("update_time").strftime("%Y-%m-%d %H:%M:%S") if isinstance(row.get("update_time"), datetime) else str(row.get("update_time") or ""),
        "age_hours_at_period_end": age,
        "is_overdue_at_period_end": bool(status in {"pending", "processing"} and age is not None and age > 72),
    }


def get_m5_05_input(settings: Settings, report_date: date | str) -> dict[str, str]:
    day = _coerce_day(report_date)
    period = period_context("complaint_weekly", day)
    with db_cursor(settings) as cur:
        evaluation = evaluate_with_cursor(cur, "complaint_weekly", day)
        period_rows = _fetchall(cur, COMPLAINT_PERIOD_SQL, period)
        open_rows = _fetchall(cur, COMPLAINT_OPEN_SQL, period)
    stats = _metric_values(evaluation)
    if len(period_rows) != int(stats["complaint_total"]):
        raise RuntimeError("M5-05 输入口径不一致：投诉明细数与 complaint_total 不一致")
    if len(open_rows) != int(stats["complaint_open_count"]):
        raise RuntimeError("M5-05 输入口径不一致：未决工单数与 complaint_open_count 不一致")
    salt = secrets.token_hex(8)
    period_items = [_complaint_item(row, period, salt) for row in period_rows]
    open_items = [_complaint_item(row, period, salt) for row in open_rows]
    period_ids = {item["ticket_ref"] for item in period_items}
    carryover_items = [item for item in open_items if item["ticket_ref"] not in period_ids]
    overdue_items = [item for item in open_items if item["is_overdue_at_period_end"]]
    if len(overdue_items) != int(stats["complaint_overdue_open_count"]):
        raise RuntimeError("M5-05 输入口径不一致：超时未决工单数与 complaint_overdue_open_count 不一致")
    categories = Counter(item["category"] or "未分类" for item in period_items)
    priorities = Counter(str(item["priority"] or "unknown") for item in period_items)
    statuses = Counter(str(item["status"] or "unknown") for item in period_items)
    start = period["start_date"]
    days = [start + timedelta(days=i) for i in range((period["end_date"] - start).days + 1)]
    daily = {d.isoformat(): 0 for d in days}
    for item in period_items:
        d = item["created_at"][:10]
        if d in daily:
            daily[d] += 1
    stats.update(
        {
            "period": _period_brief(period),
            "category_distribution_period": dict(sorted(categories.items())),
            "priority_distribution_period": dict(sorted(priorities.items())),
            "status_distribution_period": dict(sorted(statuses.items())),
            "daily_new_complaints": [{"date": k, "count": v} for k, v in daily.items()],
            "overdue_rule": "截至周期结束仍为 pending/processing，且创建至周期结束时严格超过 72 小时；包含往期遗留未决。",
            "duration_proxy_note": "源表无 resolved_at；resolved/closed 工单以 update_time 作为办结时间代理，仅供趋势参考，不是精确工单处理 SLA。",
            "satisfaction_note": "仅对非空 satisfaction 求平均；未回评工单不记为 0 分。",
            "period_complaint_count_in_material": len(period_items),
            "overdue_ticket_count_in_material": len(overdue_items),
        }
    )
    materials = {
        "period_complaints": period_items,
        "carryover_open_complaints": carryover_items,
        "overdue_open_complaints": overdue_items,
        "anonymization": "student_id 使用本次响应随机盐哈希为 student_ref；已屏蔽手机号与邮箱；不得尝试还原个人身份。",
    }
    return {
        "date_range": _period_label(period),
        "sql_stats": _dumps(stats),
        "complaints_json": _dumps(materials),
    }


# ===========================================================================
# M5-01 客户经营月分析
# ===========================================================================

CUSTOMER_LEADS_SQL = """
SELECT
    l.id, l.status, l.source_channel, l.intended_country, l.intended_major,
    l.education_level, l.background_info, l.lost_reason, l.remark,
    l.create_time, l.update_time, l.last_contact_time
FROM crm_lead AS l
WHERE l.create_time >= %s AND l.create_time < %s
ORDER BY l.id ASC
""".strip()

CUSTOMER_PROFILES_SQL = """
SELECT
    p.id, p.threshold_level, p.composite_score, p.dimension_scores,
    p.source_channel, p.has_competitor_flag, p.formal_profile_id,
    p.create_time, p.update_time
FROM potential_customer_profile AS p
WHERE p.create_time >= %s AND p.create_time < %s
ORDER BY p.id ASC
""".strip()


def _lead_item(row: dict[str, Any]) -> dict[str, Any]:
    def fmt(value: Any) -> str:
        return value.strftime("%Y-%m-%d %H:%M:%S") if isinstance(value, datetime) else ("" if value is None else str(value))

    return {
        "lead_ref": f"#L{int(row['id'])}",
        "status": row.get("status"),
        "source_channel": row.get("source_channel"),
        "intended_country": _mask_text(row.get("intended_country"), 100),
        "intended_major": _mask_text(row.get("intended_major"), 100),
        "education_level": _mask_text(row.get("education_level"), 60),
        "background_info": _mask_text(row.get("background_info"), 400),
        "lost_reason": _mask_text(row.get("lost_reason"), 250),
        "remark": _mask_text(row.get("remark"), 300),
        "created_at": fmt(row.get("create_time")),
        "updated_at": fmt(row.get("update_time")),
        "last_contact_at": fmt(row.get("last_contact_time")),
    }


def _profile_item(row: dict[str, Any]) -> dict[str, Any]:
    dimensions = row.get("dimension_scores")
    if isinstance(dimensions, (str, bytes, bytearray)):
        try:
            dimensions = json.loads(dimensions)
        except (TypeError, ValueError):
            dimensions = str(dimensions)
    return {
        "profile_ref": f"#P{int(row['id'])}",
        "threshold_level": row.get("threshold_level"),
        "composite_score": _scalar(row.get("composite_score")),
        "dimension_scores": dimensions,
        "source_channel": row.get("source_channel"),
        "has_competitor_flag": bool(row.get("has_competitor_flag")) if row.get("has_competitor_flag") is not None else None,
        "has_formal_profile": row.get("formal_profile_id") is not None,
        "created_at": row.get("create_time").strftime("%Y-%m-%d %H:%M:%S") if isinstance(row.get("create_time"), datetime) else "",
    }


def get_m5_01_input(settings: Settings, report_date: date | str) -> dict[str, str]:
    day = _coerce_day(report_date)
    period = period_context("customer_ops", day)
    with db_cursor(settings) as cur:
        evaluation = evaluate_with_cursor(cur, "customer_ops", day)
        lead_rows = _fetchall(cur, CUSTOMER_LEADS_SQL, (period["start_at"], period["end_at"]))
        profile_rows = _fetchall(cur, CUSTOMER_PROFILES_SQL, (period["start_at"], period["end_at"]))
    stats = _metric_values(evaluation)
    if len(lead_rows) != int(stats["customer_total_leads"]):
        raise RuntimeError("M5-01 输入口径不一致：线索明细数与 customer_total_leads 不一致")
    if len(profile_rows) != int(stats["customer_potential_profile_count"]):
        raise RuntimeError("M5-01 输入口径不一致：画像明细数与 customer_potential_profile_count 不一致")
    leads = [_lead_item(row) for row in lead_rows]
    profiles = [_profile_item(row) for row in profile_rows]
    signed = [item for item in leads if item["status"] == "signed"]
    lost = [item for item in leads if item["status"] == "lost"]
    high = [item for item in profiles if item["threshold_level"] == "high_intent"]
    if len(signed) != int(stats["customer_signed_leads"]):
        raise RuntimeError("M5-01 输入口径不一致：签约线索数与 customer_signed_leads 不一致")
    if len(lost) != int(stats["customer_lost_leads"]):
        raise RuntimeError("M5-01 输入口径不一致：流失线索数与 customer_lost_leads 不一致")
    if len(high) != int(stats["customer_high_intent_profile_count"]):
        raise RuntimeError("M5-01 输入口径不一致：高意向画像数与 customer_high_intent_profile_count 不一致")
    sample_limit = 12
    source_dist = Counter(str(item["source_channel"] or "unknown") for item in leads)
    status_dist = Counter(str(item["status"] or "unknown") for item in leads)
    country_dist = Counter(item["intended_country"] or "未填写" for item in leads)
    lost_reasons = Counter(item["lost_reason"] or "未填写" for item in lost)
    stats.update(
        {
            "period": _period_brief(period),
            "source_distribution_period": dict(sorted(source_dist.items())),
            "status_distribution_current": dict(sorted(status_dist.items())),
            "intended_country_distribution_period": dict(sorted(country_dist.items())),
            "lost_reason_distribution_period": dict(sorted(lost_reasons.items())),
            "sample_limit_per_cohort": sample_limit,
            "sample_counts": {
                "signed_leads": min(len(signed), sample_limit),
                "lost_leads": min(len(lost), sample_limit),
                "high_intent_profiles": min(len(high), sample_limit),
                "signed_leads_total": len(signed),
                "lost_leads_total": len(lost),
                "high_intent_profiles_total": len(high),
            },
            "snapshot_note": "线索按 create_time 归属自然月；签约/流失等状态是查询时点快照，不能当作严格历史状态。平均转化时长以 update_time 代理。",
            "materials_note": "材料不包含客户姓名、联系方式；仅保留业务特征与关联编号；每类最多 12 条，样本可能被抽样，不可用样本频数推算总量。",
        }
    )
    materials = {
        "signed_leads_sample": signed[:sample_limit],
        "lost_leads_sample": lost[:sample_limit],
        "high_intent_profiles_sample": high[:sample_limit],
        "sampling_note": f"每类最多 {sample_limit} 条；完整数量与分布以 sql_stats 为准。",
    }
    return {
        "date_range": _period_label(period),
        "sql_stats": _dumps(stats),
        "customers_json": _dumps(materials),
    }


# ===========================================================================
# M5-04 心理周报（仅返回匿名化聚合/文本材料，不返回学生身份或个体预警明细）
# ===========================================================================

PSYCH_RECORDS_SQL = """
SELECT
    r.id, r.student_id, r.emotion_tag, r.emotion_score,
    r.interaction_content, r.trigger_keywords, r.record_date, r.create_time
FROM student_psych_record AS r
WHERE r.record_date BETWEEN %s AND %s
ORDER BY r.record_date ASC, r.id ASC
""".strip()

PSYCH_ALERT_GROUPS_SQL = """
SELECT a.risk_level, a.status, COUNT(*) AS count
FROM student_psych_alert AS a
WHERE a.create_time >= %s AND a.create_time < %s
GROUP BY a.risk_level, a.status
ORDER BY a.risk_level ASC, a.status ASC
""".strip()

PSYCH_PROFILE_GROUPS_SQL = """
SELECT p.risk_level, COUNT(*) AS count
FROM student_psych_profile AS p
GROUP BY p.risk_level
ORDER BY p.risk_level ASC
""".strip()


def get_m5_04_input(settings: Settings, report_date: date | str) -> dict[str, str]:
    day = _coerce_day(report_date)
    period = period_context("psych_weekly", day)
    with db_cursor(settings) as cur:
        evaluation = evaluate_with_cursor(cur, "psych_weekly", day)
        rows = _fetchall(cur, PSYCH_RECORDS_SQL, (period["start_date"], period["end_date"]))
        alert_groups = _fetchall(cur, PSYCH_ALERT_GROUPS_SQL, (period["start_at"], period["end_at"]))
        profile_groups = _fetchall(cur, PSYCH_PROFILE_GROUPS_SQL)
    stats = _metric_values(evaluation)
    if len(rows) != int(stats["psych_checkin_count"]):
        raise RuntimeError("M5-04 输入口径不一致：记录数与 psych_checkin_count 不一致")
    salt = secrets.token_hex(8)
    records: list[dict[str, Any]] = []
    tag_counts: Counter[str] = Counter()
    keyword_counts: Counter[str] = Counter()
    daily: dict[str, dict[str, Any]] = {}
    for row in rows:
        tag = str(row.get("emotion_tag") or "")
        score = row.get("emotion_score")
        record_day = _coerce_day(row["record_date"])
        keywords = [_mask_text(k, 80) for k in _text_list(row.get("trigger_keywords"))]
        tag_counts[tag or "未标注"] += 1
        keyword_counts.update(keywords)
        item = {
            "record_ref": f"#R{int(row['id'])}",
            "student_ref": _pseudonym(row.get("student_id"), salt),
            "emotion_tag": tag,
            "emotion_score": int(score) if score is not None else None,
            "interaction_content": _mask_text(row.get("interaction_content"), 500),
            "trigger_keywords": keywords,
            "record_date": record_day.isoformat(),
        }
        records.append(item)
        bucket = daily.setdefault(
            record_day.isoformat(),
            {"date": record_day.isoformat(), "record_count": 0, "score_sum": 0, "low_signal_tag_count": 0},
        )
        bucket["record_count"] += 1
        bucket["score_sum"] += int(score) if score is not None else 0
        if tag in {"焦虑", "低落", "疲惫"}:
            bucket["low_signal_tag_count"] += 1
    daily_public = []
    for item in sorted(daily.values(), key=lambda x: x["date"]):
        count = item["record_count"]
        daily_public.append(
            {
                "date": item["date"],
                "record_count": count,
                "avg_emotion_score": round(item["score_sum"] / count, 2) if count else None,
                "low_signal_tag_count": item["low_signal_tag_count"],
            }
        )
    alert_dist = [{"risk_level": r["risk_level"], "status": r["status"], "count": int(r["count"])} for r in alert_groups]
    profile_dist = {r["risk_level"]: int(r["count"]) for r in profile_groups}
    stats.update(
        {
            "period": _period_brief(period),
            "emotion_tag_distribution_period": dict(sorted(tag_counts.items())),
            "trigger_keyword_counts_period": dict(sorted(keyword_counts.items())),
            "daily_trend": daily_public,
            "alert_risk_status_distribution_period": alert_dist,
            "current_profile_risk_distribution": profile_dist,
            "low_signal_note": "“焦虑/低落/疲惫”是源表情绪标签计数，不等同临床诊断；高风险/未闭环预警是规则触发的待关注提示，不替代专业人工评估。",
            "snapshot_note": "情绪记录按 record_date 自然周；预警按 create_time 自然周；画像风险分布为查询时当前快照，不是历史周值。",
            "materials_note": "psych_records_json 仅包含匿名化后的当周记录文本；不包含学生姓名、学号、student_id 或个体预警明细。",
        }
    )
    materials = {
        "records": records,
        "anonymization": "student_id 使用本次响应随机盐哈希为 student_ref；已屏蔽手机号、邮箱和记录编号直出身份；不得尝试还原个人身份或把匿名编号当真实学号。",
    }
    return {
        "date_range": _period_label(period),
        "sql_stats": _dumps(stats),
        "psych_records_json": _dumps(materials),
    }


__all__ = [
    "require_ext_input_access",
    "get_m5_03_input",
    "get_m5_05_input",
    "get_m5_01_input",
    "get_m5_04_input",
]
