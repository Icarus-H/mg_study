"""M5-02 员工日报汇总（日）的 Dify 工作流输入装配（只读）。

数字只来自 M5-07 的统一 SQL 指标层；文字只来自员工本人当日已提交的日报。
本模块不调用模型、不写库，也不对 AI 结果做持久化。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from config import Settings
from db import db_cursor
from services.report_service import (
    _build_daily_result,
    _coerce_day,
    _rows,
)

SQL_STATS_KEYS = (
    "due_count",
    "submitted_count",
    "unsubmitted_count",
    "supplement_count",
    "submission_rate",
    "risk_count",
)

# 仅取 M5-02 摘要所需的精简字段。只读、静态 SQL；按提交时间稳定排序。
REPORTS_INPUT_SQL = f"""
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
WHERE r.report_date = %s
  AND r.status = 'submitted'
  AND u.user_type = 'employee'
  AND u.status = 'normal'
ORDER BY r.employee_id ASC
""".strip()


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def _json_list(value: Any) -> list[Any]:
    """把 DB JSON 列归一为列表；原生 JSON 类型或字符串均兼容，坏值降级保留。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return [text]
        if isinstance(parsed, list):
            return parsed
        if parsed is None:
            return []
        return [parsed]
    return [value]


def _report_item(row: dict[str, Any]) -> dict[str, Any]:
    key_progress = _json_list(row.get("key_progress"))
    risks = _json_list(row.get("risks"))
    content = row.get("content")
    if not isinstance(content, str):
        content = "" if content is None else str(content)
    # 兼容 M3-05 汇总工作流的字段命名：优先使用结构化“今日完成”，
    # 没有结构化列表时直接回退员工提交的原始内容，绝不补写或改写事实。
    completed_today = (
        "；".join(str(item).strip() for item in key_progress if str(item).strip())
        if key_progress
        else content
    )
    next_plan = row.get("next_plan")
    return {
        "report_id": int(row["report_id"]),
        "employee_id": int(row["employee_id"]),
        "employee_name": row.get("employee_name") or "",
        "department": row.get("department") or "",
        "report_date": _json_safe(row.get("report_date")),
        "submitted_at": _json_safe(row.get("submitted_at")),
        "completed_today": completed_today,
        "key_progress": key_progress,
        "issues_and_risks": risks,
        "tomorrow_plan": "" if next_plan is None else next_plan,
        # 以下保留提交原文与既有字段名，便于核对与追溯；不包含员工联系方式等敏感信息。
        "content": content,
        "risks": risks,
        "coordination_needed": None,
    }


def get_m5_02_input(settings: Settings, report_date: date | str) -> dict[str, str]:
    """返回当前 M5-02 Dify 工作流四个输入，均为字符串。

    - ``date_range``：统计日期（YYYY-MM-DD），与 M5-07 一致。
    - ``sql_stats``：M5-07 已计算的六项指标 JSON；model 不得改写数字。
    - ``reports_json``：当日已提交在职员工日报精简列表 JSON。
    - ``unsubmitted_count``：未提交应交员工数，文本形式。

    阻断性数据异常（如时间戳倒挂、缺失核心字段）由 ``_build_daily_result`` 抛出，
    不返回半成品输入；非阻断 warning 照常返回可复现的 SQL 数字。
    """
    day = _coerce_day(report_date)
    with db_cursor(settings) as cur:
        result = _build_daily_result(cur, day)
        rows = _rows(cur, REPORTS_INPUT_SQL, (day,))

    metrics = {item["metric_key"]: item for item in result["metrics"]}
    stats: dict[str, Any] = {"report_date": day.isoformat()}
    for key in SQL_STATS_KEYS:
        stats[key] = _json_safe(metrics[key]["value"])

    reports = [_report_item(row) for row in rows]
    if len(reports) != int(stats["submitted_count"]):
        # SQL 指标和明细来自同一只读库；出现不一致时宁可失败也不给模型互相矛盾的数字/名单。
        raise RuntimeError(
            "M5-02 输入口径不一致：reports_json 条数与 submitted_count 不一致"
        )

    return {
        "date_range": day.isoformat(),
        "sql_stats": json.dumps(stats, ensure_ascii=False, separators=(",", ":")),
        "reports_json": json.dumps(reports, ensure_ascii=False, separators=(",", ":")),
        "unsubmitted_count": str(int(stats["unsubmitted_count"])),
    }


# 便于调用方识别来源；不参与计算。
__all__ = [
    "REPORTS_INPUT_SQL",
    "SQL_STATS_KEYS",
    "get_m5_02_input",
]
