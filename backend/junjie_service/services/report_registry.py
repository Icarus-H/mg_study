"""M5-08 指标注册表与参数化只读 SQL 模板。

所有可直接展示/喂给模型的扩展指标必须先在这里注册。SQL 模板是静态常量，
只使用引擎生成的时间窗口参数；不拼接任何用户输入，不接受写语句。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import re
from statistics import median
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from config import Settings
from db import db_cursor
from services.report_service import ReportServiceError, _coerce_day

CODE_PARAM = 4001
REGISTRY_SCHEMA_VERSION = "junjie.m5-08.metrics.v1"
REPORT_TYPES = ("customer_ops", "weekly_summary", "complaint_weekly", "psych_weekly")


@dataclass(frozen=True)
class MetricSpec:
    metric_key: str
    report_type: str
    label: str
    unit: str
    description: str
    formula: str
    source_tables: tuple[str, ...]
    params: tuple[str, ...]
    sql_template: str
    value_mode: str = "scalar"

    def public(self, *, include_sql: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "metric_key": self.metric_key,
            "report_type": self.report_type,
            "label": self.label,
            "unit": self.unit,
            "description": self.description,
            "formula": self.formula,
            "source_tables": list(self.source_tables),
            "params": list(self.params),
            "value_mode": self.value_mode,
        }
        if include_sql:
            data["sql_template"] = self.sql_template
        return data


_SPECS: list[MetricSpec] = []


def _register(
    key: str,
    report_type: str,
    label: str,
    unit: str,
    description: str,
    formula: str,
    source_tables: tuple[str, ...],
    params: tuple[str, ...],
    sql: str,
    value_mode: str = "scalar",
) -> None:
    if value_mode not in {"scalar", "median"}:
        raise ValueError(f"unsupported value_mode: {value_mode}")
    clean_sql = sql.strip()
    # 参数元数据直接由静态 SQL 推导，避免公开口径与真实绑定参数不一致。
    bound_params = tuple(re.findall(r"%\((\w+)\)s", clean_sql))
    _SPECS.append(
        MetricSpec(
            metric_key=key,
            report_type=report_type,
            label=label,
            unit=unit,
            description=description,
            formula=formula,
            source_tables=source_tables,
            params=bound_params,
            sql_template=clean_sql,
            value_mode=value_mode,
        )
    )


_ACTIVE_STAFF_FROM = """
FROM sys_user AS u
INNER JOIN sys_organization AS o
  ON o.org_name = u.department
 AND o.status = 1
WHERE u.user_type = 'employee'
  AND u.status = 'normal'
""".strip()

# ---------------------------------------------------------------------------
# M5-03 周报（自然周：周一 00:00 至下周一 00:00，左闭右开）
# ---------------------------------------------------------------------------

_WEEKLY_REPORT_FROM = """
FROM employee_daily_report AS r
INNER JOIN sys_user AS u ON u.id = r.employee_id
INNER JOIN sys_organization AS o
  ON o.org_name = u.department
 AND o.status = 1
WHERE r.report_date BETWEEN %(start_date)s AND %(end_date)s
  AND u.user_type = 'employee'
  AND u.status = 'normal'
""".strip()

_register(
    "weekly_due_count", "weekly_summary", "周应交日报数", "人次",
    "统计周内在职应交员工数 × 7 天。",
    "在职员工数（user_type='employee'、status='normal'、所属启用部门） × 7",
    ("sys_user", "sys_organization"),
    (),
    f"SELECT COUNT(*) * 7 AS value {_ACTIVE_STAFF_FROM}",
)
_register(
    "weekly_submitted_count", "weekly_summary", "周已提交日报数", "人次",
    "统计周内应交员工的已提交日报行数（员工+日报日期唯一）。",
    "COUNT(r.id)：r.status='submitted' 且 r.report_date 在统计周内",
    ("employee_daily_report", "sys_user", "sys_organization"),
    (),
    f"SELECT COUNT(*) AS value {_WEEKLY_REPORT_FROM} AND r.status = 'submitted'",
)
_register(
    "weekly_unsubmitted_count", "weekly_summary", "周未提交日报数", "人次",
    "应交人次减去已提交人次（下限 0）。",
    "MAX(weekly_due_count - weekly_submitted_count, 0)",
    ("employee_daily_report", "sys_user", "sys_organization"),
    (),
    f"""
SELECT GREATEST(
  (SELECT COUNT(*) * 7 {_ACTIVE_STAFF_FROM})
  - (SELECT COUNT(*) {_WEEKLY_REPORT_FROM} AND r.status = 'submitted'), 0
) AS value
""".strip(),
)
_register(
    "weekly_submission_rate", "weekly_summary", "周提交率", "%",
    "周已提交人次 / 周应交人次 × 100，保留两位小数；应交为 0 时记 0。",
    "ROUND(weekly_submitted_count / weekly_due_count * 100, 2)",
    ("employee_daily_report", "sys_user", "sys_organization"),
    (),
    f"""
SELECT ROUND(
  (SELECT COUNT(*) {_WEEKLY_REPORT_FROM} AND r.status = 'submitted') * 100.0
  / NULLIF((SELECT COUNT(*) * 7 {_ACTIVE_STAFF_FROM}), 0), 2
) AS value
""".strip(),
)
_register(
    "weekly_supplement_count", "weekly_summary", "周补交日报数", "人次",
    "统计周内已提交且 DATE(create_time) 晚于日报日期的应交员工日报。",
    "COUNT(*)：status='submitted' 且 DATE(create_time) > r.report_date",
    ("employee_daily_report", "sys_user", "sys_organization"),
    (),
    f"""
SELECT COUNT(*) AS value {_WEEKLY_REPORT_FROM}
  AND r.status = 'submitted'
  AND DATE(r.create_time) > r.report_date
""".strip(),
)
_register(
    "weekly_reporting_employee_count", "weekly_summary", "周有日报员工数", "人",
    "统计周内至少提交过一份日报的应交员工去重人数。",
    "COUNT(DISTINCT r.employee_id)：status='submitted'",
    ("employee_daily_report", "sys_user", "sys_organization"),
    (),
    f"""
SELECT COUNT(DISTINCT r.employee_id) AS value {_WEEKLY_REPORT_FROM}
  AND r.status = 'submitted'
""".strip(),
)
_register(
    "weekly_risk_item_count", "weekly_summary", "周日报有效风险条数", "条",
    "统计周内应交员工已提交日报的 risks 数组真实元素数，排除“无重大风险/无风险/无/无异常/正常/none/N/A/na/null/-”等占位项。",
    "JSON_TABLE 展开 risks；TRIM 后非占位项计数（同 M5-07 risk_count 口径）",
    ("employee_daily_report", "sys_user", "sys_organization"),
    (),
    f"""
SELECT COUNT(*) AS value
FROM employee_daily_report AS r
INNER JOIN sys_user AS u ON u.id = r.employee_id
INNER JOIN sys_organization AS o
  ON o.org_name = u.department
 AND o.status = 1
JOIN JSON_TABLE(
  CASE WHEN JSON_TYPE(r.risks) = 'ARRAY' THEN r.risks ELSE JSON_ARRAY() END,
  '$[*]' COLUMNS (risk_text VARCHAR(500) PATH '$')
) AS jt
WHERE r.report_date BETWEEN %(start_date)s AND %(end_date)s
  AND r.status = 'submitted'
  AND u.user_type = 'employee'
  AND u.status = 'normal'
  AND jt.risk_text IS NOT NULL
  AND TRIM(jt.risk_text) <> ''
  AND LOWER(TRIM(jt.risk_text)) NOT IN
      ('无重大风险', '无风险', '无', '无异常', '正常', 'none', 'n/a', 'na', 'null', '-')
""".strip(),
)
_register(
    "weekly_previous_submitted_count", "weekly_summary", "上周已提交日报数", "人次",
    "上一自然周应交员工的已提交日报行数，用于周环比。",
    "同 weekly_submitted_count，时间窗口为上周一至上周日",
    ("employee_daily_report", "sys_user", "sys_organization"),
    ("prev_start_date", "prev_end_date"),
    f"""
SELECT COUNT(*) AS value
FROM employee_daily_report AS r
INNER JOIN sys_user AS u ON u.id = r.employee_id
INNER JOIN sys_organization AS o
  ON o.org_name = u.department
 AND o.status = 1
WHERE r.report_date BETWEEN %(prev_start_date)s AND %(prev_end_date)s
  AND u.user_type = 'employee' AND u.status = 'normal'
  AND r.status = 'submitted'
""".strip(),
)
_register(
    "weekly_previous_submission_rate", "weekly_summary", "上周提交率", "%",
    "上周已提交人次 / (当前在职应交员工数 × 7) × 100，保留两位小数。",
    "ROUND(weekly_previous_submitted_count / (当前在职应交员工数 * 7) * 100, 2)",
    ("employee_daily_report", "sys_user", "sys_organization"),
    ("prev_start_date", "prev_end_date"),
    f"""
SELECT ROUND(
  (SELECT COUNT(*) FROM employee_daily_report AS r
   INNER JOIN sys_user AS u ON u.id = r.employee_id
   INNER JOIN sys_organization AS o ON o.org_name = u.department AND o.status = 1
   WHERE r.report_date BETWEEN %(prev_start_date)s AND %(prev_end_date)s
     AND u.user_type = 'employee' AND u.status = 'normal'
     AND r.status = 'submitted') * 100.0
  / NULLIF((SELECT COUNT(*) * 7 {_ACTIVE_STAFF_FROM}), 0), 2
) AS value
""".strip(),
)
_register(
    "weekly_submission_rate_wow", "weekly_summary", "周提交率环比变化", "百分点",
    "本周提交率减去上周提交率（百分点，非相对百分比）；本周与上周应交分母相同。",
    "ROUND(weekly_submission_rate - weekly_previous_submission_rate, 2)",
    ("employee_daily_report", "sys_user", "sys_organization"),
    ("prev_start_date", "prev_end_date"),
    f"""
SELECT ROUND(
  COALESCE((SELECT ROUND(
    (SELECT COUNT(*) {_WEEKLY_REPORT_FROM} AND r.status = 'submitted') * 100.0
    / NULLIF((SELECT COUNT(*) * 7 {_ACTIVE_STAFF_FROM}), 0), 2)), 0)
  - COALESCE((SELECT ROUND(
    (SELECT COUNT(*) FROM employee_daily_report AS r
     INNER JOIN sys_user AS u ON u.id = r.employee_id
     INNER JOIN sys_organization AS o ON o.org_name = u.department AND o.status = 1
     WHERE r.report_date BETWEEN %(prev_start_date)s AND %(prev_end_date)s
       AND u.user_type = 'employee' AND u.status = 'normal'
       AND r.status = 'submitted') * 100.0
    / NULLIF((SELECT COUNT(*) * 7 {_ACTIVE_STAFF_FROM}), 0), 2)), 0), 2
) AS value
""".strip(),
)

# ---------------------------------------------------------------------------
# M5-05 投诉周报（ticket_type='complaint'，按 create_time 归属自然周）
# ---------------------------------------------------------------------------

_COMPLAINT_WEEK_WHERE = """
FROM student_feedback_ticket AS t
WHERE t.ticket_type = 'complaint'
  AND t.create_time >= %(start_at)s
  AND t.create_time < %(end_at)s
""".strip()
_COMPLAINT_PREV_SUB = """
SELECT COUNT(*) FROM student_feedback_ticket AS t
WHERE t.ticket_type = 'complaint'
  AND t.create_time >= %(prev_start_at)s
  AND t.create_time < %(prev_end_at)s
""".strip()

_register(
    "complaint_total", "complaint_weekly", "本周投诉量", "件",
    "统计周内新建的投诉工单数（ticket_type='complaint'，不含咨询/建议）。",
    "COUNT(*)：ticket_type='complaint' 且 create_time ∈ [本周一00:00, 下周一00:00)",
    ("student_feedback_ticket",), (),
    f"SELECT COUNT(*) AS value {_COMPLAINT_WEEK_WHERE}",
)
_register(
    "complaint_previous_total", "complaint_weekly", "上周投诉量", "件",
    "上一自然周新建的投诉工单数，用于环比。",
    "COUNT(*)：create_time ∈ [上周一00:00, 本周一00:00)",
    ("student_feedback_ticket",), ("prev_start_at", "prev_end_at"),
    f"SELECT ({_COMPLAINT_PREV_SUB}) AS value",
)
_register(
    "complaint_mom_change_rate", "complaint_weekly", "投诉量环比", "%",
    "（本周投诉量 − 上周投诉量）/ 上周投诉量 × 100，保留两位小数；上周为 0 时返回 null，不能解读为 0。",
    "ROUND((complaint_total - complaint_previous_total) / NULLIF(complaint_previous_total, 0) * 100, 2)",
    ("student_feedback_ticket",), ("prev_start_at", "prev_end_at"),
    f"""
SELECT ROUND(
  ((SELECT COUNT(*) {_COMPLAINT_WEEK_WHERE}) - ({_COMPLAINT_PREV_SUB})) * 100.0
  / NULLIF(({_COMPLAINT_PREV_SUB}), 0), 2
) AS value
""".strip(),
)
for _status, _key, _label in (
    ("pending", "complaint_pending_count", "本周待处理投诉"),
    ("processing", "complaint_processing_count", "本周处理中投诉"),
    ("resolved", "complaint_resolved_count", "本周已解决投诉"),
    ("closed", "complaint_closed_count", "本周已关闭投诉"),
):
    _register(
        _key, "complaint_weekly", _label, "件",
        f"统计周内新建且当前状态为 {_status} 的投诉工单数（状态为查询时快照）。",
        f"COUNT(*) WHERE status='{_status}' 且 create_time ∈ 统计周",
        ("student_feedback_ticket",), (),
        f"SELECT COUNT(*) AS value {_COMPLAINT_WEEK_WHERE} AND t.status = '{_status}'",
    )
_register(
    "complaint_avg_resolution_hours", "complaint_weekly", "平均处理时长", "小时",
    "统计周内新建且当前状态为 resolved/closed 的投诉，用时按 update_time 作为办结时间代理；保留两位小数。",
    "ROUND(AVG(TIMESTAMPDIFF(SECOND, t.create_time, t.update_time) / 3600.0), 2)；仅 resolved/closed",
    ("student_feedback_ticket",), (),
    f"""
SELECT ROUND(AVG(TIMESTAMPDIFF(SECOND, t.create_time, t.update_time) / 3600.0), 2) AS value
{_COMPLAINT_WEEK_WHERE}
  AND t.status IN ('resolved', 'closed')
  AND t.update_time >= t.create_time
""".strip(),
)
_register(
    "complaint_median_resolution_hours", "complaint_weekly", "处理时长中位数", "小时",
    "统计周内新建且当前状态为 resolved/closed 的投诉；中位数由 Python statistics.median 对 SQL 返回的逐单用时代理计算，保留两位小数。",
    "median(TIMESTAMPDIFF(SECOND, create_time, update_time) / 3600.0)；仅 resolved/closed",
    ("student_feedback_ticket",), (),
    f"""
SELECT TIMESTAMPDIFF(SECOND, t.create_time, t.update_time) / 3600.0 AS value
{_COMPLAINT_WEEK_WHERE}
  AND t.status IN ('resolved', 'closed')
  AND t.update_time >= t.create_time
ORDER BY value ASC
""".strip(),
    value_mode="median",
)
_register(
    "complaint_satisfaction_avg", "complaint_weekly", "平均满意度", "分",
    "统计周内新建投诉中非空 satisfaction 的算术平均，保留两位小数；无有效评价时返回 null。",
    "ROUND(AVG(satisfaction), 2) WHERE satisfaction IS NOT NULL",
    ("student_feedback_ticket",), (),
    f"""
SELECT ROUND(AVG(t.satisfaction), 2) AS value
{_COMPLAINT_WEEK_WHERE}
  AND t.satisfaction IS NOT NULL
""".strip(),
)
_register(
    "complaint_overdue_open_count", "complaint_weekly", "期末超时未决投诉", "件",
    "截至统计周期结束（下周一 00:00 前）仍为 pending/processing 且创建已严格超过 72 小时的投诉存量；包含本周之前创建的未决工单。",
    "COUNT(*) WHERE ticket_type='complaint' AND status IN ('pending','processing') AND create_time < end_at AND TIMESTAMPDIFF(SECOND, create_time, end_at) > 72*3600",
    ("student_feedback_ticket",), ("end_at",),
    """
SELECT COUNT(*) AS value
FROM student_feedback_ticket AS t
WHERE t.ticket_type = 'complaint'
  AND t.status IN ('pending', 'processing')
  AND t.create_time < %(end_at)s
  AND TIMESTAMPDIFF(SECOND, t.create_time, %(end_at)s) > 72 * 3600
""".strip(),
)
_register(
    "complaint_open_count", "complaint_weekly", "期末未决投诉存量", "件",
    "截至统计周期结束仍为 pending/processing 的全部投诉（不限创建周）。",
    "COUNT(*) WHERE status IN ('pending','processing') AND create_time < end_at",
    ("student_feedback_ticket",), ("end_at",),
    """
SELECT COUNT(*) AS value
FROM student_feedback_ticket AS t
WHERE t.ticket_type = 'complaint'
  AND t.status IN ('pending', 'processing')
  AND t.create_time < %(end_at)s
""".strip(),
)
_register(
    "complaint_overdue_open_rate", "complaint_weekly", "期末未决投诉超时率", "%",
    "超时未决投诉数 / 期末未决投诉存量 × 100，保留两位小数；存量为 0 时返回 null。",
    "ROUND(complaint_overdue_open_count / NULLIF(complaint_open_count, 0) * 100, 2)",
    ("student_feedback_ticket",), ("end_at",),
    """
SELECT ROUND(
  SUM(CASE WHEN TIMESTAMPDIFF(SECOND, t.create_time, %(end_at)s) > 72 * 3600 THEN 1 ELSE 0 END) * 100.0
  / NULLIF(COUNT(*), 0), 2
) AS value
FROM student_feedback_ticket AS t
WHERE t.ticket_type = 'complaint'
  AND t.status IN ('pending', 'processing')
  AND t.create_time < %(end_at)s
""".strip(),
)

# ---------------------------------------------------------------------------
# M5-01 客户经营（自然月，按 crm_lead.create_time；状态为查询时快照）
# ---------------------------------------------------------------------------

_LEAD_MONTH_WHERE = """
FROM crm_lead AS l
WHERE l.create_time >= %(start_at)s
  AND l.create_time < %(end_at)s
""".strip()
_LEAD_PREV_COUNT = """
SELECT COUNT(*) FROM crm_lead AS l
WHERE l.create_time >= %(prev_start_at)s
  AND l.create_time < %(prev_end_at)s
""".strip()

_register(
    "customer_total_leads", "customer_ops", "新增线索总数", "条",
    "统计月内新建的 crm_lead 线索数；按账期归属，状态为查询时快照。",
    "COUNT(*)：crm_lead.create_time ∈ [月初00:00, 下月初00:00)",
    ("crm_lead",), (),
    f"SELECT COUNT(*) AS value {_LEAD_MONTH_WHERE}",
)
_register(
    "customer_previous_leads", "customer_ops", "上月新增线索数", "条",
    "上一自然月新建线索数，用于环比。",
    "COUNT(*)：crm_lead.create_time ∈ 上月自然月",
    ("crm_lead",), ("prev_start_at", "prev_end_at"),
    f"SELECT ({_LEAD_PREV_COUNT}) AS value",
)
_register(
    "customer_new_leads_mom_rate", "customer_ops", "新增线索环比", "%",
    "（本月新增线索 − 上月新增线索）/ 上月新增线索 × 100，保留两位小数；上月为 0 返回 null。",
    "ROUND((customer_total_leads - customer_previous_leads) / NULLIF(customer_previous_leads, 0) * 100, 2)",
    ("crm_lead",), ("prev_start_at", "prev_end_at"),
    f"""
SELECT ROUND(
  ((SELECT COUNT(*) {_LEAD_MONTH_WHERE}) - ({_LEAD_PREV_COUNT})) * 100.0
  / NULLIF(({_LEAD_PREV_COUNT}), 0), 2
) AS value
""".strip(),
)
_register(
    "customer_intent_leads", "customer_ops", "新增有效意向线索", "条",
    "本月新增线索中当前状态为 new / contacting / qualified 的线索数（不含 signed / lost）。",
    "COUNT(*)：状态 IN ('new','contacting','qualified')",
    ("crm_lead",), (),
    f"""
SELECT COUNT(*) AS value {_LEAD_MONTH_WHERE}
  AND l.status IN ('new', 'contacting', 'qualified')
""".strip(),
)
_register(
    "customer_signed_leads", "customer_ops", "本月新增已签约线索", "条",
    "本月新增线索中当前状态为 signed 的数量；属于本月新增 cohort 的成交状态，不是全量签约数。",
    "COUNT(*) WHERE status='signed' 且 create_time ∈ 本月",
    ("crm_lead",), (),
    f"SELECT COUNT(*) AS value {_LEAD_MONTH_WHERE} AND l.status = 'signed'",
)
_register(
    "customer_lost_leads", "customer_ops", "本月新增已流失线索", "条",
    "本月新增线索中当前状态为 lost 的数量。",
    "COUNT(*) WHERE status='lost' 且 create_time ∈ 本月",
    ("crm_lead",), (),
    f"SELECT COUNT(*) AS value {_LEAD_MONTH_WHERE} AND l.status = 'lost'",
)
_register(
    "customer_lead_conversion_rate", "customer_ops", "新增线索签约转化率", "%",
    "本月新增线索中当前 signed 数 / 本月新增线索总数 × 100，保留两位小数；总数为 0 返回 null。",
    "ROUND(customer_signed_leads / NULLIF(customer_total_leads, 0) * 100, 2)",
    ("crm_lead",), (),
    f"""
SELECT ROUND(
  SUM(CASE WHEN l.status = 'signed' THEN 1 ELSE 0 END) * 100.0 / NULLIF(COUNT(*), 0), 2
) AS value {_LEAD_MONTH_WHERE}
""".strip(),
)
_register(
    "customer_churn_rate", "customer_ops", "新增线索流失率", "%",
    "本月新增线索中当前 lost 数 / 本月新增线索总数 × 100，保留两位小数；总数为 0 返回 null。",
    "ROUND(customer_lost_leads / NULLIF(customer_total_leads, 0) * 100, 2)",
    ("crm_lead",), (),
    f"""
SELECT ROUND(
  SUM(CASE WHEN l.status = 'lost' THEN 1 ELSE 0 END) * 100.0 / NULLIF(COUNT(*), 0), 2
) AS value {_LEAD_MONTH_WHERE}
""".strip(),
)
_register(
    "customer_avg_conversion_days", "customer_ops", "平均签约转化时长", "天",
    "本月新增且当前 signed 的线索中，按查询时快照的 update_time 作为签约时间代理（可能晚于统计月末）。保留两位小数；无符合条件的样本返回 null。",
    "ROUND(AVG(TIMESTAMPDIFF(SECOND, create_time, update_time) / 86400.0), 2)；本月新增且当前 signed，update_time >= create_time",
    ("crm_lead",), (),
    """
SELECT ROUND(AVG(TIMESTAMPDIFF(SECOND, l.create_time, l.update_time) / 86400.0), 2) AS value
FROM crm_lead AS l
WHERE l.create_time >= %(start_at)s AND l.create_time < %(end_at)s
  AND l.status = 'signed'
  AND l.update_time >= l.create_time
""".strip(),
)
_register(
    "customer_follow_up_count", "customer_ops", "本月跟进记录数", "次",
    "统计月内新建的客户跟进记录数（crm_follow_up.create_time 落在本月）。",
    "COUNT(*)：crm_follow_up.create_time ∈ 本月",
    ("crm_follow_up",), (),
    """
SELECT COUNT(*) AS value
FROM crm_follow_up AS f
WHERE f.create_time >= %(start_at)s AND f.create_time < %(end_at)s
""".strip(),
)
_register(
    "customer_potential_profile_count", "customer_ops", "本月新增潜客画像数", "份",
    "统计月内新建的 potential_customer_profile 画像数。",
    "COUNT(*)：potential_customer_profile.create_time ∈ 本月",
    ("potential_customer_profile",), (),
    """
SELECT COUNT(*) AS value
FROM potential_customer_profile AS p
WHERE p.create_time >= %(start_at)s AND p.create_time < %(end_at)s
""".strip(),
)
_register(
    "customer_high_intent_profile_count", "customer_ops", "本月新增高意向画像数", "份",
    "本月新建潜客画像中 threshold_level='high_intent' 的数量。",
    "COUNT(*) WHERE threshold_level='high_intent' 且 create_time ∈ 本月",
    ("potential_customer_profile",), (),
    """
SELECT COUNT(*) AS value
FROM potential_customer_profile AS p
WHERE p.create_time >= %(start_at)s AND p.create_time < %(end_at)s
  AND p.threshold_level = 'high_intent'
""".strip(),
)

# ---------------------------------------------------------------------------
# M5-04 心理周报（记录按 record_date 自然周；预警按 create_time 自然周）
# ---------------------------------------------------------------------------

_register(
    "psych_checkin_count", "psych_weekly", "周情绪打卡记录数", "条",
    "统计周内 student_psych_record.record_date 落在 [周一, 周日] 的记录数。",
    "COUNT(*) WHERE record_date BETWEEN start_date AND end_date",
    ("student_psych_record",), (),
    """
SELECT COUNT(*) AS value
FROM student_psych_record AS r
WHERE r.record_date BETWEEN %(start_date)s AND %(end_date)s
""".strip(),
)
_register(
    "psych_checkin_student_count", "psych_weekly", "周打卡去重学生数", "人",
    "统计周内产生情绪记录的学生去重人数。",
    "COUNT(DISTINCT student_id) WHERE record_date ∈ 统计周",
    ("student_psych_record",), (),
    """
SELECT COUNT(DISTINCT r.student_id) AS value
FROM student_psych_record AS r
WHERE r.record_date BETWEEN %(start_date)s AND %(end_date)s
""".strip(),
)
_register(
    "psych_avg_emotion_score", "psych_weekly", "本周平均情绪评分", "分",
    "统计周内情绪记录 emotion_score 的算术平均，保留两位小数；无记录返回 null。评分含义按源表定义，本口径不做临床解释。",
    "ROUND(AVG(emotion_score), 2) WHERE record_date ∈ 统计周",
    ("student_psych_record",), (),
    """
SELECT ROUND(AVG(r.emotion_score), 2) AS value
FROM student_psych_record AS r
WHERE r.record_date BETWEEN %(start_date)s AND %(end_date)s
""".strip(),
)
_register(
    "psych_previous_avg_emotion_score", "psych_weekly", "上周平均情绪评分", "分",
    "上一自然周情绪记录 emotion_score 的算术平均，保留两位小数；无记录返回 null。",
    "ROUND(AVG(emotion_score), 2) WHERE record_date ∈ 上周",
    ("student_psych_record",), ("prev_start_date", "prev_end_date"),
    """
SELECT ROUND(AVG(r.emotion_score), 2) AS value
FROM student_psych_record AS r
WHERE r.record_date BETWEEN %(prev_start_date)s AND %(prev_end_date)s
""".strip(),
)
_register(
    "psych_low_mood_tag_count", "psych_weekly", "周焦虑/低落/疲惫标签记录数", "条",
    "统计周内 emotion_tag 属于“焦虑、低落、疲惫”的记录数（源表情绪标签计数，不等同临床诊断或风险等级）。",
    "COUNT(*) WHERE emotion_tag IN ('焦虑','低落','疲惫') AND record_date ∈ 统计周",
    ("student_psych_record",), (),
    """
SELECT COUNT(*) AS value
FROM student_psych_record AS r
WHERE r.record_date BETWEEN %(start_date)s AND %(end_date)s
  AND r.emotion_tag IN ('焦虑', '低落', '疲惫')
""".strip(),
)
_register(
    "psych_alert_count", "psych_weekly", "周新增预警数", "条",
    "统计周内新建的心理预警数（create_time ∈ [周一00:00, 下周一00:00)）。",
    "COUNT(*)：student_psych_alert.create_time ∈ 统计周",
    ("student_psych_alert",), (),
    """
SELECT COUNT(*) AS value
FROM student_psych_alert AS a
WHERE a.create_time >= %(start_at)s AND a.create_time < %(end_at)s
""".strip(),
)
_register(
    "psych_open_alert_count", "psych_weekly", "周新增未闭环预警数", "条",
    "统计周内新建且当前状态为 pending/following 的预警数（状态为查询时快照）。",
    "COUNT(*) WHERE create_time ∈ 统计周 AND status IN ('pending','following')",
    ("student_psych_alert",), (),
    """
SELECT COUNT(*) AS value
FROM student_psych_alert AS a
WHERE a.create_time >= %(start_at)s AND a.create_time < %(end_at)s
  AND a.status IN ('pending', 'following')
""".strip(),
)
_register(
    "psych_high_alert_count", "psych_weekly", "周新增高风险预警数", "条",
    "统计周内新建且 risk_level='high' 的预警数。",
    "COUNT(*) WHERE create_time ∈ 统计周 AND risk_level='high'",
    ("student_psych_alert",), (),
    """
SELECT COUNT(*) AS value
FROM student_psych_alert AS a
WHERE a.create_time >= %(start_at)s AND a.create_time < %(end_at)s
  AND a.risk_level = 'high'
""".strip(),
)
_register(
    "psych_high_open_alert_count", "psych_weekly", "周新增高风险未闭环预警数", "条",
    "统计周内新建、risk_level='high' 且当前 pending/following 的预警数。",
    "COUNT(*) WHERE create_time ∈ 统计周 AND risk_level='high' AND status IN ('pending','following')",
    ("student_psych_alert",), (),
    """
SELECT COUNT(*) AS value
FROM student_psych_alert AS a
WHERE a.create_time >= %(start_at)s AND a.create_time < %(end_at)s
  AND a.risk_level = 'high'
  AND a.status IN ('pending', 'following')
""".strip(),
)
_register(
    "psych_high_risk_profile_count", "psych_weekly", "当前高风险画像人数", "人",
    "student_psych_profile 当前快照中 risk_level='high' 的人数；不是历史归档时点值，不能归因为本周新增。",
    "COUNT(*) WHERE risk_level='high'（当前画像快照）",
    ("student_psych_profile",), (),
    "SELECT COUNT(*) AS value FROM student_psych_profile AS p WHERE p.risk_level = 'high'",
)

REGISTRY: dict[str, MetricSpec] = {spec.metric_key: spec for spec in _SPECS}
if len(REGISTRY) != len(_SPECS):
    raise RuntimeError("duplicate metric_key in M5-08 registry")


def list_metrics(
    report_type: str | None = None, *, include_sql: bool = True
) -> list[dict[str, Any]]:
    if report_type is not None and report_type not in REPORT_TYPES:
        raise ReportServiceError(CODE_PARAM, "不支持的 report_type", {"report_type": report_type})
    return [
        spec.public(include_sql=include_sql)
        for spec in _SPECS
        if report_type is None or spec.report_type == report_type
    ]


def get_metric(metric_key: str) -> MetricSpec:
    spec = REGISTRY.get(str(metric_key or "").strip())
    if spec is None:
        raise ReportServiceError(
            CODE_PARAM, "指标未在 M5-08 注册，禁止使用未登记口径", {"metric_key": metric_key}
        )
    return spec


def metric_keys_for_type(report_type: str) -> list[str]:
    if report_type not in REPORT_TYPES:
        raise ReportServiceError(CODE_PARAM, "不支持的 report_type", {"report_type": report_type})
    return [spec.metric_key for spec in _SPECS if spec.report_type == report_type]


def period_context(report_type: str, report_date: date | str | None = None) -> dict[str, Any]:
    if report_type not in REPORT_TYPES:
        raise ReportServiceError(CODE_PARAM, "不支持的 report_type", {"report_type": report_type})
    if report_date is None:
        day = date.today()
    else:
        day = _coerce_day(report_date)
    if report_type == "customer_ops":
        start = day.replace(day=1)
        end_next = date(start.year + (1 if start.month == 12 else 0), 1 if start.month == 12 else start.month + 1, 1)
        prev_start = (start - timedelta(days=1)).replace(day=1)
        prev_end_next = start
        window_kind = "natural_month"
    else:
        start = day - timedelta(days=day.weekday())
        end_next = start + timedelta(days=7)
        prev_start = start - timedelta(days=7)
        prev_end_next = start
        window_kind = "natural_week"
    end = end_next - timedelta(days=1)
    prev_end = prev_end_next - timedelta(days=1)
    start_at = datetime.combine(start, time.min)
    end_at = datetime.combine(end_next, time.min)
    prev_start_at = datetime.combine(prev_start, time.min)
    prev_end_at = datetime.combine(prev_end_next, time.min)
    return {
        "report_type": report_type,
        "report_date": day,
        "window_type": window_kind,
        "start_date": start,
        "end_date": end,
        "start_at": start_at,
        "end_at": end_at,
        "prev_start_date": prev_start,
        "prev_end_date": prev_end,
        "prev_start_at": prev_start_at,
        "prev_end_at": prev_end_at,
    }


def context_public(context: dict[str, Any]) -> dict[str, Any]:
    def fmt(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat(sep=" ", timespec="seconds")
        if isinstance(value, date):
            return value.isoformat()
        return value

    return {
        "report_type": context["report_type"],
        "report_date": context["report_date"].isoformat(),
        "window_type": context["window_type"],
        "start_date": context["start_date"].isoformat(),
        "end_date": context["end_date"].isoformat(),
        "start_at": context["start_at"].isoformat(sep=" ", timespec="seconds"),
        "end_at": context["end_at"].isoformat(sep=" ", timespec="seconds"),
        "prev_start_date": context["prev_start_date"].isoformat(),
        "prev_end_date": context["prev_end_date"].isoformat(),
        "comparison": {
            "start_at": context["prev_start_at"].isoformat(sep=" ", timespec="seconds"),
            "end_at": context["prev_end_at"].isoformat(sep=" ", timespec="seconds"),
        },
    }


def _coerce_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _execute_spec(cur: Any, spec: MetricSpec, context: dict[str, Any]) -> Any:
    # 仅使用注册表内的静态模板；参数名来自 spec.params，全部由引擎上下文提供。
    if spec.value_mode == "median":
        cur.execute(spec.sql_template, context)
        rows = cur.fetchall() or []
        values = [float(row["value"]) for row in rows if row.get("value") is not None]
        return round(float(median(values)), 2) if values else None
    cur.execute(spec.sql_template, context)
    row = cur.fetchone()
    if not row or row.get("value") is None:
        return None
    return _coerce_value(row.get("value"))


def evaluate_with_cursor(
    cur: Any,
    report_type: str,
    report_date: date | str,
    metric_keys: Iterable[str] | str | None = None,
) -> dict[str, Any]:
    context = period_context(report_type, report_date)
    if isinstance(metric_keys, str):
        keys = [part.strip() for part in metric_keys.split(",") if part.strip()]
    elif metric_keys is None:
        keys = metric_keys_for_type(report_type)
    else:
        keys = [str(key).strip() for key in metric_keys if str(key).strip()]
    if not keys:
        raise ReportServiceError(CODE_PARAM, "metric_keys 不能为空")
    specs: list[MetricSpec] = []
    seen: set[str] = set()
    for key in keys:
        spec = get_metric(key)
        if spec.report_type != report_type:
            raise ReportServiceError(
                CODE_PARAM,
                "指标所属 report_type 与本次查询不一致",
                {"metric_key": key, "metric_report_type": spec.report_type, "report_type": report_type},
            )
        if spec.metric_key not in seen:
            specs.append(spec)
            seen.add(spec.metric_key)
    public_context = context_public(context)
    items: list[dict[str, Any]] = []
    for spec in specs:
        value = _execute_spec(cur, spec, context)
        items.append(
            {
                "metric_key": spec.metric_key,
                "label": spec.label,
                "value": value,
                "unit": spec.unit,
                "description": spec.description,
                "formula": spec.formula,
                "source_tables": list(spec.source_tables),
                "time_range": {
                    "start": public_context["start_date"],
                    "end": public_context["end_date"],
                    "window_type": public_context["window_type"],
                },
                "params": list(spec.params),
                "sql_template": spec.sql_template,
                "value_mode": spec.value_mode,
            }
        )
    return {
        "registry_schema_version": REGISTRY_SCHEMA_VERSION,
        "report_type": report_type,
        "report_date": context["report_date"].isoformat(),
        "period": public_context,
        "metrics": items,
    }


def evaluate_metrics(
    settings: Settings,
    report_type: str,
    report_date: date | str | None = None,
    metric_keys: Iterable[str] | str | None = None,
) -> dict[str, Any]:
    if report_type not in REPORT_TYPES:
        raise ReportServiceError(CODE_PARAM, "不支持的 report_type", {"report_type": report_type})
    if report_date is None:
        report_date = datetime.now(ZoneInfo(settings.report_timezone)).date()
    with db_cursor(settings) as cur:
        return evaluate_with_cursor(cur, report_type, report_date, metric_keys)


__all__ = [
    "MetricSpec",
    "REGISTRY",
    "REGISTRY_SCHEMA_VERSION",
    "REPORT_TYPES",
    "context_public",
    "evaluate_metrics",
    "evaluate_with_cursor",
    "get_metric",
    "list_metrics",
    "metric_keys_for_type",
    "period_context",
]
