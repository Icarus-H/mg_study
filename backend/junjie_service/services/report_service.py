"""M5-07 智能报告数据底座：统一只读指标 SQL、数据校验、钻取与快照留痕。

边界：
- 上游业务表（sys_user、sys_organization、employee_daily_report）只读；
- 仅向 junjie 自己的 report_generation 表 INSERT 快照；
- 所有外部输入只通过参数化占位符进入 SQL；指标键只从静态白名单选择。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from config import Settings
from db import db_cursor

REPORT_TYPE_DAILY = "daily_summary"
SNAPSHOT_VERSION = "junjie.m5-07.v1"
ALERT_THRESHOLD_PERCENT = 300.0
CODE_PARAM = 4001

METRIC_KEYS = (
    "due_count",
    "submitted_count",
    "unsubmitted_count",
    "supplement_count",
    "submission_rate",
    "risk_count",
    "unsubmitted_list",
)
ALERT_METRIC_KEYS = (
    "due_count",
    "submitted_count",
    "unsubmitted_count",
    "supplement_count",
    "submission_rate",
    "risk_count",
)

_DUE_EMPLOYEE_JOIN = """
    JOIN sys_organization o
      ON o.org_name = u.department
     AND o.status = 1
"""

# ---------------------------------------------------------------------------
# 统一 SQL 指标层：所有查询均是静态 SELECT，参数只有 report_date
# ---------------------------------------------------------------------------

PERIOD_ROW_COUNT_SQL = """
SELECT COUNT(*) AS value
FROM employee_daily_report
WHERE report_date = %s
"""

MISSING_ROWS_SQL = """
SELECT
    r.id,
    r.employee_id,
    r.report_date,
    r.status,
    r.create_time,
    r.update_time,
    CASE
        WHEN r.risks IS NULL OR JSON_TYPE(r.risks) <> 'ARRAY' THEN 1
        ELSE 0
    END AS risks_missing
FROM employee_daily_report r
WHERE r.report_date = %s
  AND (
      r.employee_id IS NULL
      OR r.report_date IS NULL
      OR r.status IS NULL
      OR r.create_time IS NULL
      OR r.update_time IS NULL
      OR r.risks IS NULL
      OR JSON_TYPE(r.risks) <> 'ARRAY'
  )
ORDER BY r.id ASC
"""

INVERSION_ROWS_SQL = """
SELECT
    r.id,
    r.employee_id,
    r.report_date,
    r.create_time,
    r.update_time,
    CASE WHEN DATE(r.create_time) < r.report_date THEN 1 ELSE 0 END
        AS create_before_report_date,
    CASE WHEN r.update_time < r.create_time THEN 1 ELSE 0 END
        AS update_before_create
FROM employee_daily_report r
WHERE r.report_date = %s
  AND (
      DATE(r.create_time) < r.report_date
      OR r.update_time < r.create_time
  )
ORDER BY r.id ASC
"""

DUE_COUNT_SQL = f"""
SELECT COUNT(DISTINCT u.id) AS value
FROM sys_user u
{_DUE_EMPLOYEE_JOIN}
WHERE u.user_type = 'employee'
  AND u.status = 'normal'
"""

SUBMITTED_COUNT_SQL = f"""
SELECT COUNT(DISTINCT r.employee_id) AS value
FROM employee_daily_report r
JOIN sys_user u ON u.id = r.employee_id
{_DUE_EMPLOYEE_JOIN}
WHERE r.report_date = %s
  AND r.status = 'submitted'
  AND u.user_type = 'employee'
  AND u.status = 'normal'
"""

UNSUBMITTED_COUNT_SQL = f"""
SELECT COUNT(DISTINCT u.id) AS value
FROM sys_user u
{_DUE_EMPLOYEE_JOIN}
WHERE u.user_type = 'employee'
  AND u.status = 'normal'
  AND NOT EXISTS (
      SELECT 1
      FROM employee_daily_report r
      WHERE r.employee_id = u.id
        AND r.report_date = %s
        AND r.status = 'submitted'
  )
"""

SUPPLEMENT_COUNT_SQL = f"""
SELECT COUNT(DISTINCT r.employee_id) AS value
FROM employee_daily_report r
JOIN sys_user u ON u.id = r.employee_id
{_DUE_EMPLOYEE_JOIN}
WHERE r.report_date = %s
  AND r.status = 'submitted'
  AND DATE(r.create_time) > r.report_date
  AND u.user_type = 'employee'
  AND u.status = 'normal'
"""

_RISK_JOIN = """
    JOIN JSON_TABLE(
        r.risks, '$[*]' COLUMNS (risk_text VARCHAR(1000) PATH '$')
    ) jt ON TRUE
"""
_RISK_PLACEHOLDER_FILTER = """
  AND jt.risk_text IS NOT NULL
  AND TRIM(jt.risk_text) <> ''
  AND LOWER(TRIM(jt.risk_text)) NOT IN (
      '无重大风险', '无风险', '无', '无异常', '正常', 'none', 'n/a', 'na', 'null', '-'
  )
"""

RISK_COUNT_SQL = f"""
SELECT COUNT(*) AS value
FROM employee_daily_report r
JOIN sys_user u ON u.id = r.employee_id
{_DUE_EMPLOYEE_JOIN}
{_RISK_JOIN}
WHERE r.report_date = %s
  AND r.status = 'submitted'
  AND u.user_type = 'employee'
  AND u.status = 'normal'
{_RISK_PLACEHOLDER_FILTER}
"""

UNSUBMITTED_LIST_SQL = f"""
SELECT DISTINCT
    u.id AS user_id,
    u.real_name,
    u.department,
    o.id AS organization_id,
    o.org_name
FROM sys_user u
{_DUE_EMPLOYEE_JOIN}
WHERE u.user_type = 'employee'
  AND u.status = 'normal'
  AND NOT EXISTS (
      SELECT 1
      FROM employee_daily_report r
      WHERE r.employee_id = u.id
        AND r.report_date = %s
        AND r.status = 'submitted'
  )
ORDER BY u.id ASC
"""

# ---------------------------------------------------------------------------
# 钻取 SQL：与指标严格同口径，返回源记录的工作字段（不返回 raw_content/content）
# ---------------------------------------------------------------------------

DUE_DRILLDOWN_SQL = f"""
SELECT DISTINCT
    u.id AS user_id,
    u.real_name,
    u.department,
    o.id AS organization_id,
    o.org_name
FROM sys_user u
{_DUE_EMPLOYEE_JOIN}
WHERE u.user_type = 'employee'
  AND u.status = 'normal'
ORDER BY u.id ASC
"""

_SUBMITTED_SELECT = f"""
SELECT
    r.id AS report_id,
    r.employee_id,
    u.real_name,
    u.department,
    r.report_date,
    r.status,
    r.create_time,
    r.update_time
FROM employee_daily_report r
JOIN sys_user u ON u.id = r.employee_id
{_DUE_EMPLOYEE_JOIN}
"""
_SUBMITTED_FILTER = """
WHERE r.report_date = %s
  AND r.status = 'submitted'
  AND u.user_type = 'employee'
  AND u.status = 'normal'
"""
SUBMITTED_DRILLDOWN_SQL = (
    _SUBMITTED_SELECT
    + _SUBMITTED_FILTER
    + "ORDER BY r.employee_id ASC, r.id ASC"
)
SUPPLEMENT_DRILLDOWN_SQL = (
    _SUBMITTED_SELECT
    + _SUBMITTED_FILTER
    + "  AND DATE(r.create_time) > r.report_date\n"
    + "ORDER BY r.employee_id ASC, r.id ASC"
)
SUBMISSION_RATE_DRILLDOWN_SQL = """
SELECT
    u.id AS user_id,
    u.real_name,
    u.department,
    o.id AS organization_id,
    o.org_name,
    CASE WHEN sr.employee_id IS NULL THEN 0 ELSE 1 END AS submitted,
    sr.report_id,
    sr.report_status,
    sr.create_time,
    sr.update_time
FROM sys_user u
JOIN sys_organization o
  ON o.org_name = u.department
 AND o.status = 1
LEFT JOIN (
    SELECT
        r.id AS report_id,
        r.employee_id,
        r.status AS report_status,
        r.create_time,
        r.update_time
    FROM employee_daily_report r
    WHERE r.report_date = %s
      AND r.status = 'submitted'
) sr ON sr.employee_id = u.id
WHERE u.user_type = 'employee'
  AND u.status = 'normal'
ORDER BY u.id ASC
"""

RISK_DRILLDOWN_SQL = f"""
SELECT
    r.id AS report_id,
    r.employee_id,
    u.real_name,
    u.department,
    r.report_date,
    r.status,
    jt.risk_text AS risk_item,
    r.create_time,
    r.update_time
FROM employee_daily_report r
JOIN sys_user u ON u.id = r.employee_id
{_DUE_EMPLOYEE_JOIN}
{_RISK_JOIN}
WHERE r.report_date = %s
  AND r.status = 'submitted'
  AND u.user_type = 'employee'
  AND u.status = 'normal'
{_RISK_PLACEHOLDER_FILTER}
ORDER BY r.employee_id ASC, r.id ASC, jt.risk_text ASC
"""

DRILLDOWN_SQL = {
    "due_count": DUE_DRILLDOWN_SQL,
    "submitted_count": SUBMITTED_DRILLDOWN_SQL,
    "unsubmitted_count": UNSUBMITTED_LIST_SQL,
    "supplement_count": SUPPLEMENT_DRILLDOWN_SQL,
    "submission_rate": SUBMISSION_RATE_DRILLDOWN_SQL,
    "risk_count": RISK_DRILLDOWN_SQL,
    "unsubmitted_list": UNSUBMITTED_LIST_SQL,
}

INSERT_SNAPSHOT_SQL = """
INSERT INTO report_generation
    (report_type, report_title, report_content, period_start, period_end,
     generated_by, status, sql_stats)
VALUES (%s, %s, %s, %s, %s, %s, 'completed', %s)
"""

SELECT_SNAPSHOT_SQL = """
SELECT
    id,
    report_type,
    report_title,
    report_content,
    period_start,
    period_end,
    generated_by,
    status,
    error_message,
    sql_stats,
    create_time
FROM report_generation
WHERE id = %s
  AND report_type = %s
"""

METRIC_META: dict[str, dict[str, str]] = {
    "due_count": {
        "unit": "人",
        "source_table": "sys_user + sys_organization",
        "formula": (
            "COUNT(DISTINCT u.id)：sys_user 中 user_type='employee' 且 status='normal'，"
            "且 department 对应 status=1 的 sys_organization.org_name"
        ),
    },
    "submitted_count": {
        "unit": "人",
        "source_table": "employee_daily_report + sys_user + sys_organization",
        "formula": (
            "COUNT(DISTINCT r.employee_id)：当日 status='submitted' 且属于应交员工名单"
        ),
    },
    "unsubmitted_count": {
        "unit": "人",
        "source_table": "sys_user + sys_organization + employee_daily_report",
        "formula": "应交员工中不存在当日 status='submitted' 日报的人数",
    },
    "supplement_count": {
        "unit": "人",
        "source_table": "employee_daily_report + sys_user + sys_organization",
        "formula": (
            "COUNT(DISTINCT r.employee_id)：应交员工当日 status='submitted' 且 "
            "DATE(create_time) > report_date（补交）"
        ),
    },
    "submission_rate": {
        "unit": "%",
        "source_table": "employee_daily_report + sys_user + sys_organization",
        "formula": (
            "ROUND(submitted_count / due_count * 100, 2)；due_count=0 时取 0.00"
        ),
    },
    "risk_count": {
        "unit": "条",
        "source_table": "employee_daily_report + sys_user + sys_organization",
        "formula": (
            "应交员工当日已提交（submitted）日报的 risks 数组元素总数；"
            "剔除“无重大风险/无风险/无/无异常/正常/none/N/A/na/null/-”等占位项"
        ),
    },
    "unsubmitted_list": {
        "unit": "人",
        "source_table": "sys_user + sys_organization + employee_daily_report",
        "formula": "应交员工名单 − 当日已提交员工名单，按 user_id 升序返回",
    },
}


class ReportServiceError(Exception):
    """统一业务错误，由路由层包装为 {code,message,data}。"""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ReportValidationError(ReportServiceError):
    """数据质量校验拦截（时间倒挂 / 缺失值）。"""


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _coerce_day(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ReportServiceError(CODE_PARAM, "report_date 必须是 YYYY-MM-DD 日期") from exc
    raise ReportServiceError(CODE_PARAM, "report_date 必须是 YYYY-MM-DD 日期")


def _rows(cur: Any, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    cur.execute(sql, params if params else None)
    fetched = cur.fetchall() or []
    return [_json_safe(dict(row)) for row in fetched]


def _scalar_value(cur: Any, sql: str, params: tuple[Any, ...] = ()) -> int:
    cur.execute(sql, params if params else None)
    row = cur.fetchone()
    if not row:
        return 0
    value = row.get("value")
    return int(value) if value is not None else 0


def _scalar_values(cur: Any, day: date) -> dict[str, int | float]:
    """五个 SQL 计数 + 一个由 SQL 计数派生的提交率。"""
    due_count = _scalar_value(cur, DUE_COUNT_SQL)
    submitted_count = _scalar_value(cur, SUBMITTED_COUNT_SQL, (day,))
    unsubmitted_count = _scalar_value(cur, UNSUBMITTED_COUNT_SQL, (day,))
    supplement_count = _scalar_value(cur, SUPPLEMENT_COUNT_SQL, (day,))
    risk_count = _scalar_value(cur, RISK_COUNT_SQL, (day,))
    submission_rate = (
        round(submitted_count * 100.0 / due_count, 2) if due_count > 0 else 0.0
    )
    return {
        "due_count": due_count,
        "submitted_count": submitted_count,
        "unsubmitted_count": unsubmitted_count,
        "supplement_count": supplement_count,
        "submission_rate": submission_rate,
        "risk_count": risk_count,
    }


def _drilldown_query(metric_key: str, day: date) -> str:
    return "/api/junjie/report/drilldown?" + urlencode(
        {"metric_key": metric_key, "report_date": day.isoformat()}
    )


def _build_metrics(
    values: dict[str, int | float], unsubmitted_rows: list[dict[str, Any]], day: date
) -> list[dict[str, Any]]:
    metrics: list[dict[str, Any]] = []
    for key in METRIC_KEYS:
        meta = METRIC_META[key]
        value: Any = values[key] if key != "unsubmitted_list" else unsubmitted_rows
        metrics.append(
            {
                "metric_key": key,
                "value": value,
                "unit": meta["unit"],
                "formula": meta["formula"],
                "source_table": meta["source_table"],
                "time_range": {"start": day.isoformat(), "end": day.isoformat()},
                "drilldown_query": _drilldown_query(key, day),
            }
        )
    return metrics


def _missing_fields(row: dict[str, Any]) -> list[str]:
    fields: list[str] = []
    for name in ("employee_id", "report_date", "status", "create_time", "update_time"):
        if row.get(name) is None:
            fields.append(name)
    if row.get("risks_missing") or row.get("risks") is None:
        fields.append("risks")
    return fields


def _validate_period(cur: Any, day: date) -> dict[str, Any]:
    """对指定日期的日报原始行做缺失值与时间倒挂检查。

    时间倒挂定义：
    - DATE(create_time) < report_date（报告日期之前就创建）；
    - update_time < create_time（更新时间早于创建时间）。
    发现缺失值或倒挂时在 errors 中返回可核对的记录 id 与字段，不返回正文。
    """
    row_count = _scalar_value(cur, PERIOD_ROW_COUNT_SQL, (day,))
    errors: list[dict[str, Any]] = []
    if row_count <= 0:
        return {"report_date": day.isoformat(), "row_count": 0, "errors": errors}

    missing_rows = _rows(cur, MISSING_ROWS_SQL, (day,))
    if missing_rows:
        detail_rows = [
            {
                "id": row.get("id"),
                "employee_id": row.get("employee_id"),
                "missing_fields": _missing_fields(row),
            }
            for row in missing_rows
        ]
        errors.append(
            {
                "code": "MISSING_REQUIRED_VALUES",
                "message": (
                    f"{day.isoformat()} 有 {len(detail_rows)} 条日报缺少必填字段或 risks 不是 JSON 数组，已拦截"
                ),
                "row_count": len(detail_rows),
                "rows": detail_rows,
            }
        )

    inversion_rows = _rows(cur, INVERSION_ROWS_SQL, (day,))
    if inversion_rows:
        detail_rows = []
        for row in inversion_rows:
            issues: list[str] = []
            if row.get("create_before_report_date"):
                issues.append("create_time_before_report_date")
            if row.get("update_before_create"):
                issues.append("update_time_before_create_time")
            detail_rows.append(
                {
                    "id": row.get("id"),
                    "employee_id": row.get("employee_id"),
                    "report_date": row.get("report_date"),
                    "create_time": row.get("create_time"),
                    "update_time": row.get("update_time"),
                    "issues": issues,
                }
            )
        errors.append(
            {
                "code": "TIMESTAMP_INVERSION",
                "message": (
                    f"{day.isoformat()} 有 {len(detail_rows)} 条日报时间戳倒挂"
                    "（创建时间早于报告日期，或更新时间早于创建时间），已拦截"
                ),
                "row_count": len(detail_rows),
                "rows": detail_rows,
            }
        )
    return {"report_date": day.isoformat(), "row_count": row_count, "errors": errors}


def _calculate_alerts(
    current: dict[str, int | float],
    previous: dict[str, int | float],
    threshold_percent: float = ALERT_THRESHOLD_PERCENT,
) -> list[dict[str, Any]]:
    """对六个标量指标计算环比并提示异常波动。

    - 上涨：标准环比 (本期-上期)/上期*100 > 阈值，告警；上期为 0、本期>0 时
      无法得到有限百分比，按零基数异常增长告警。
    - 下跌：非负指标的标准环比最低只有 -100%，无法用标准公式表达“跌超
      300%”。因此除标准跌幅外，另计算“相对本期低值”的跌幅
      (上期-本期)/本期*100，超过阈值时按暴跌告警；本期降为 0 时按极端
      下跌告警。两条口径均在 change_percent/drop_percent 中明示。
    """
    alerts: list[dict[str, Any]] = []
    for key in ALERT_METRIC_KEYS:
        cur_value = current.get(key)
        prev_value = previous.get(key)
        if cur_value is None or prev_value is None:
            continue
        if cur_value == prev_value:
            continue
        if prev_value == 0:
            if cur_value > 0:
                alerts.append(
                    {
                        "metric_key": key,
                        "previous": prev_value,
                        "current": cur_value,
                        "change_percent": None,
                        "threshold_percent": threshold_percent,
                        "direction": "up",
                        "message": (
                            f"{key} 上期为 0、本期为 {cur_value}，无法计算有限百分比，按零基数异常增长告警"
                        ),
                    }
                )
            continue
        change_percent = round((cur_value - prev_value) * 100.0 / prev_value, 2)
        if cur_value == 0:
            alerts.append(
                {
                    "metric_key": key,
                    "previous": prev_value,
                    "current": cur_value,
                    "change_percent": change_percent,
                    "drop_percent": None,
                    "threshold_percent": threshold_percent,
                    "direction": "down",
                    "message": (
                        f"{key} 从 {prev_value} 降至 0，标准环比 {change_percent:.2f}%；"
                        "相对本期零值跌幅无法计算有限百分比，按极端下跌告警"
                    ),
                }
            )
            continue
        if cur_value < prev_value:
            drop_percent = round((prev_value - cur_value) * 100.0 / cur_value, 2)
            if drop_percent > threshold_percent:
                alerts.append(
                    {
                        "metric_key": key,
                        "previous": prev_value,
                        "current": cur_value,
                        "change_percent": change_percent,
                        "drop_percent": drop_percent,
                        "threshold_percent": threshold_percent,
                        "direction": "down",
                        "message": (
                            f"{key} 标准环比 {change_percent:.2f}%；相对本期值"
                            f"减少 {drop_percent:.2f}%，超过阈值 {threshold_percent:g}%，按暴跌告警"
                        ),
                    }
                )
            continue
        if change_percent > threshold_percent:
            direction = "up"
            alerts.append(
                {
                    "metric_key": key,
                    "previous": prev_value,
                    "current": cur_value,
                    "change_percent": change_percent,
                    "drop_percent": None,
                    "threshold_percent": threshold_percent,
                    "direction": direction,
                    "message": (
                        f"{key} 环比上升 {change_percent:.2f}%，"
                        f"超过阈值 {threshold_percent:g}%"
                    ),
                }
            )
    return alerts


def _validation_payload(
    current_check: dict[str, Any],
    previous_check: dict[str, Any] | None,
    warnings: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
) -> dict[str, Any]:
    if current_check["errors"]:
        status = "blocked"
    elif warnings or alerts:
        status = "warning"
    else:
        status = "ok"
    return {
        "status": status,
        "errors": current_check["errors"],
        "warnings": warnings,
        "alerts": alerts,
        "threshold_percent": ALERT_THRESHOLD_PERCENT,
        "row_counts": {
            "current": current_check["row_count"],
            "previous": previous_check["row_count"] if previous_check else None,
        },
    }


def _build_daily_result(cur: Any, day: date) -> dict[str, Any]:
    previous_day = day - timedelta(days=1)
    current_check = _validate_period(cur, day)
    warnings: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    previous_check: dict[str, Any] | None = None

    if current_check["errors"]:
        validation = _validation_payload(current_check, None, warnings, alerts)
        raise ReportValidationError(
            CODE_PARAM,
            "日报数据校验未通过，已拦截",
            {
                "report_date": day.isoformat(),
                "previous_date": previous_day.isoformat(),
                "validation": validation,
            },
        )

    values = _scalar_values(cur, day)
    unsubmitted_rows = _rows(cur, UNSUBMITTED_LIST_SQL, (day,))
    metrics = _build_metrics(values, unsubmitted_rows, day)

    if current_check["row_count"] == 0:
        warnings.append(
            {
                "code": "EMPTY_DAILY_REPORT",
                "message": (
                    f"{day.isoformat()} 无日报记录（空表或零条），指标按零条口径返回并提示；未计算环比"
                ),
            }
        )
    else:
        previous_check = _validate_period(cur, previous_day)
        if previous_check["row_count"] == 0:
            warnings.append(
                {
                    "code": "NO_BASELINE_DATA",
                    "message": (
                        f"上一自然日 {previous_day.isoformat()} 无日报记录，"
                        "无法计算环比（未触发环比告警）"
                    ),
                }
            )
        elif previous_check["errors"]:
            warnings.append(
                {
                    "code": "BASELINE_INVALID",
                    "message": (
                        f"上一自然日 {previous_day.isoformat()} 数据校验未通过，"
                        "为保证可比性未计算环比（不影响本期指标）"
                    ),
                    "baseline_errors": previous_check["errors"],
                }
            )
        else:
            previous_values = _scalar_values(cur, previous_day)
            alerts = _calculate_alerts(values, previous_values, ALERT_THRESHOLD_PERCENT)

    validation = _validation_payload(
        current_check, previous_check, warnings, alerts
    )
    return {
        "report_date": day.isoformat(),
        "previous_date": previous_day.isoformat(),
        "metrics": metrics,
        "validation": validation,
    }


def get_daily_metrics(settings: Settings, report_date: date | str) -> dict[str, Any]:
    """只读计算某日全部 M5-02 日报指标；被校验拦截时抛 ReportValidationError。"""
    day = _coerce_day(report_date)
    with db_cursor(settings) as cur:
        return _build_daily_result(cur, day)


def get_drilldown(
    settings: Settings, metric_key: str, report_date: date | str
) -> dict[str, Any]:
    """按指标同口径反查原始只读记录；指标键只接受白名单。"""
    day = _coerce_day(report_date)
    key = (metric_key or "").strip()
    sql = DRILLDOWN_SQL.get(key)
    if sql is None:
        raise ReportServiceError(
            CODE_PARAM,
            "不支持的指标键",
            {"metric_key": key, "allowed": list(DRILLDOWN_SQL)},
        )
    with db_cursor(settings) as cur:
        check = _validate_period(cur, day)
        if check["errors"]:
            validation = _validation_payload(check, None, [], [])
            raise ReportValidationError(
                CODE_PARAM,
                "日报数据校验未通过，已拦截",
                {
                    "report_date": day.isoformat(),
                    "validation": validation,
                },
            )
        # 应交员工名单 SQL 不按日期过滤（与 due_count 同口径），其余钻取按日期参数化。
        params = (day,) if "%s" in sql else ()
        items = _rows(cur, sql, params)
        validation = {
            "status": "warning" if check["row_count"] == 0 else "ok",
            "row_count": check["row_count"],
            "warnings": (
                [
                    {
                        "code": "EMPTY_DAILY_REPORT",
                        "message": f"{day.isoformat()} 无日报记录（空表或零条）",
                    }
                ]
                if check["row_count"] == 0
                else []
            ),
        }
        return {
            "metric_key": key,
            "report_date": day.isoformat(),
            "items": items,
            "total": len(items),
            "validation": validation,
        }


def generate_daily_summary(
    settings: Settings, report_date: date | str, generated_by: int | None = None
) -> dict[str, Any]:
    """生成员工日报汇总（日）快照并写入 report_generation.sql_stats。

    校验拦截时不写入任何报告行；有 warning/alert 时仍保存，并把 warning/alert
    原样写入 sql_stats 便于追溯。
    """
    day = _coerce_day(report_date)
    with db_cursor(settings) as cur:
        result = _build_daily_result(cur, day)
        generated_at = (
            datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        )
        snapshot = {
            "schema_version": SNAPSHOT_VERSION,
            "generated_at": generated_at,
            "report_date": result["report_date"],
            "previous_date": result["previous_date"],
            "metrics": result["metrics"],
            "validation": result["validation"],
        }
        title = f"员工日报汇总（{day.isoformat()}）"
        report_content = {
            "report_type": REPORT_TYPE_DAILY,
            "report_date": result["report_date"],
            "metrics": {
                metric["metric_key"]: metric["value"] for metric in result["metrics"]
            },
            "validation_status": result["validation"]["status"],
        }
        cur.execute(
            INSERT_SNAPSHOT_SQL,
            (
                REPORT_TYPE_DAILY,
                title,
                json.dumps(report_content, ensure_ascii=False),
                day,
                day,
                generated_by,
                json.dumps(snapshot, ensure_ascii=False),
            ),
        )
        report_id = int(cur.lastrowid)
        cur.execute(SELECT_SNAPSHOT_SQL, (report_id, REPORT_TYPE_DAILY))
        stored = cur.fetchone()
        return {
            "report_id": report_id,
            "report_type": REPORT_TYPE_DAILY,
            "report_title": title,
            "report_date": result["report_date"],
            "status": "completed",
            "generated_at": generated_at,
            "generated_by": generated_by,
            "created_at": _json_safe(stored.get("create_time")) if stored else None,
            "metrics": result["metrics"],
            "validation": result["validation"],
            "sql_stats": snapshot,
        }


def _parse_json_cell(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def get_daily_summary(settings: Settings, report_id: int) -> dict[str, Any]:
    """按 report_generation.id 读取日报汇总快照及 sql_stats，便于追溯。"""
    with db_cursor(settings) as cur:
        cur.execute(SELECT_SNAPSHOT_SQL, (report_id, REPORT_TYPE_DAILY))
        row = cur.fetchone()
        if not row:
            raise ReportServiceError(
                CODE_PARAM, "日报汇总快照不存在", {"report_id": report_id}
            )
        data = _json_safe(dict(row))
        data["report_content"] = _parse_json_cell(data.get("report_content"))
        data["sql_stats"] = _parse_json_cell(data.get("sql_stats"))
        return data
