"""M5-06 报告通用能力：预览/确认归档/版本历史/重跑/导出/调度/失败告警。

当前已接入自动生成：daily_summary（复用 M5-07 的只读 SQL 指标与校验）。
其他报告类型可按同一骨架接入；未接入的类型在手动生成时返回 4001，
在调度列表中标记 supported=false，不会被注册为定时任务。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

from config import Settings
from db import db_cursor
from schemas.report import (
    ReportPreviewRequest,
    ScheduleCreateRequest,
    ScheduleUpdateRequest,
)
from services.notification_client import notify_report_failure
from services.report_export import (
    METRIC_LABELS,
    REPORT_TYPE_LABELS,
    build_report_html,
    build_report_pdf,
    build_report_xlsx,
    metric_display,
    metric_name,
)
from services.report_permissions import (
    CODE_FORBIDDEN,
    CODE_PARAM as PERMISSION_PARAM,
    MANAGER_REPORT_TYPES,
    REPORT_TYPES,
    TEAM_LEADER_DEPARTMENT_TYPES,
    Actor,
    can_access_report,
    can_generate_report,
    can_modify_schedule,
    can_view_schedule,
    normalize_scope,
    resolve_actor,
    validate_department_scope,
)
from services import report_service
from services.report_service import (
    METRIC_META,
    SNAPSHOT_VERSION,
    ReportServiceError,
    ReportValidationError,
    _build_daily_result,
    _json_safe,
)

logger = logging.getLogger("junjie.report.workflow")

CODE_PARAM = PERMISSION_PARAM
CODE_INTERNAL = 5000
IMPLEMENTED_TYPES = frozenset({"daily_summary"})
SCHEDULE_STATUSES = (0, 1)
REPORT_STATUSES = ("generating", "completed", "failed")

REPORT_COLUMNS = """
    id, report_type, report_title, report_content, report_html,
    period_start, period_end, generated_by, status, error_message,
    sql_stats, version_no, is_formal, is_current, source_report_id,
    trigger_source, schedule_id, template_config, department_scope,
    confirmed_by, confirmed_at, notification_status, notification_error,
    create_time
"""
REPORT_SELECT = f"SELECT {REPORT_COLUMNS} FROM report_generation"
SCHEDULE_COLUMNS = """
    id, report_type, schedule_name, schedule_cron, recipients, status,
    last_run_time, template_config, department_scope, config_kind,
    dashboard_config, create_time, update_time
"""
SCHEDULE_SELECT = f"SELECT {SCHEDULE_COLUMNS} FROM report_schedule"

INSERT_REPORT_SQL = """
INSERT INTO report_generation
    (report_type, report_title, report_content, report_html,
     period_start, period_end, generated_by, status, error_message, sql_stats,
     version_no, is_formal, is_current, source_report_id, trigger_source,
     schedule_id, template_config, department_scope, confirmed_by, confirmed_at,
     notification_status, notification_error)
VALUES
    (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
     %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def _truncate(value: Any, limit: int) -> str:
    text = str(value if value is not None else "")
    return text[:limit]


def _now_utc_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _tz(settings: Settings) -> ZoneInfo:
    try:
        return ZoneInfo(settings.report_timezone or "Asia/Shanghai")
    except Exception as exc:  # noqa: BLE001
        raise ReportServiceError(
            CODE_PARAM,
            "REPORT_TIMEZONE 配置不是有效时区",
            {"report_timezone": settings.report_timezone},
        ) from exc


def _today(settings: Settings) -> date:
    return datetime.now(_tz(settings)).date()


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise ReportServiceError(CODE_PARAM, "日期必须是 YYYY-MM-DD 格式") from exc
    raise ReportServiceError(CODE_PARAM, "日期必须是 YYYY-MM-DD 格式")


def _json_cell(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _template_dict(value: Any) -> dict[str, str] | None:
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        data = value.model_dump(exclude_none=True)
    elif isinstance(value, dict):
        data = value
    else:
        return None
    cleaned = {
        key: str(data[key]).strip()
        for key in ("title", "subtitle", "footer")
        if data.get(key) is not None and str(data[key]).strip()
    }
    return cleaned or None


def _template_json(value: Any) -> str | None:
    template = _template_dict(value)
    return json.dumps(template, ensure_ascii=False) if template else None


def _default_title(report_type: str, day: date) -> str:
    if report_type == "daily_summary":
        return f"员工日报汇总（{day.isoformat()}）"
    return f"{REPORT_TYPE_LABELS.get(report_type, report_type)}（{day.isoformat()}）"


def _lineage_where(
    report_type: str, period_start: Any, period_end: Any, scope: str | None
) -> tuple[str, list[Any]]:
    sql = "report_type = %s AND period_start = %s AND period_end = %s"
    params: list[Any] = [report_type, period_start, period_end]
    if scope is None:
        sql += " AND department_scope IS NULL"
    else:
        sql += " AND department_scope = %s"
        params.append(scope)
    return sql, params


def _next_version(
    cur: Any, report_type: str, period_start: Any, period_end: Any, scope: str | None
) -> int:
    where, params = _lineage_where(report_type, period_start, period_end, scope)
    cur.execute(
        "SELECT id, version_no FROM report_generation "
        f"WHERE {where} AND is_formal = 1 "
        "ORDER BY version_no DESC, id DESC LIMIT 1 FOR UPDATE",
        tuple(params),
    )
    row = cur.fetchone()
    if not row:
        return 1
    try:
        return int(row["version_no"] or 0) + 1
    except (KeyError, TypeError, ValueError):
        return 1


def _demote_current(
    cur: Any,
    report_type: str,
    period_start: Any,
    period_end: Any,
    scope: str | None,
    *,
    keep_id: int | None = None,
) -> None:
    where, params = _lineage_where(report_type, period_start, period_end, scope)
    sql = f"UPDATE report_generation SET is_current = 0 WHERE {where} AND is_current = 1"
    if keep_id is not None:
        sql += " AND id <> %s"
        params.append(keep_id)
    cur.execute(sql, tuple(params))


def _select_report(cur: Any, report_id: int, *, for_update: bool = False) -> dict[str, Any] | None:
    sql = f"{REPORT_SELECT} WHERE id = %s"
    if for_update:
        sql += " FOR UPDATE"
    cur.execute(sql, (report_id,))
    return cur.fetchone()


def _decode_report_row(
    row: dict[str, Any], *, include_html: bool = False, include_stats: bool = True
) -> dict[str, Any]:
    data = _json_safe(dict(row))
    content = _json_cell(data.get("report_content"))
    data["report_content"] = content
    content_dict = content if isinstance(content, dict) else {}
    header = content_dict.get("header") if isinstance(content_dict.get("header"), dict) else {}
    data["template_config"] = _json_cell(data.get("template_config"))
    data["sql_caliber"] = header.get("sql_caliber") or (
        _json_cell(data.get("sql_stats") or {}).get("sql_caliber")
        if isinstance(_json_cell(data.get("sql_stats") or {}), dict)
        else None
    )
    if include_stats:
        data["sql_stats"] = _json_cell(data.get("sql_stats"))
    else:
        data.pop("sql_stats", None)
    if not include_html:
        data.pop("report_html", None)
    data["is_formal"] = bool(data.get("is_formal"))
    data["is_current"] = bool(data.get("is_current"))
    data["stage"] = (
        "draft"
        if data.get("status") == "completed" and not data.get("is_formal")
        else "failed"
        if data.get("status") == "failed"
        else "formal"
        if data.get("is_formal")
        else data.get("status")
    )
    return data


def _build_daily_payload(
    cur: Any,
    day: date,
    settings: Settings,
    *,
    template_config: dict[str, str] | None,
    scope: str | None,
    generated_by: int | None,
    generated_by_name: str,
) -> dict[str, Any]:
    result = _build_daily_result(cur, day)
    template = _template_dict(template_config) or {}
    title = template.get("title") or _default_title("daily_summary", day)
    subtitle = template.get("subtitle") or "员工日报指标快照 · 统计口径与明细可追溯"
    footer = template.get("footer") or "数据来源：教育服务系统 · junjie_service 自动生成"
    generated_at = _now_utc_iso()
    scope_label = "全公司" if scope is None else scope
    metrics = result["metrics"]
    source_tables: list[str] = []
    for meta in METRIC_META.values():
        for part in str(meta.get("source_table") or "").split("+"):
            table = part.strip()
            if table and table not in source_tables:
                source_tables.append(table)
    source_tables.sort()
    formulas = [
        {
            "metric_key": metric.get("metric_key"),
            "name": metric_name(str(metric.get("metric_key") or "")),
            "unit": metric.get("unit"),
            "source_table": metric.get("source_table"),
            "formula": metric.get("formula"),
        }
        for metric in metrics
    ]
    previous_day = result["previous_date"]
    caliber = {
        "caliber_version": SNAPSHOT_VERSION,
        "report_type": "daily_summary",
        "statistical_window": {
            "start": day.isoformat(),
            "end": day.isoformat(),
            "start_at": f"{day.isoformat()} 00:00:00",
            "end_at": f"{day.isoformat()} 23:59:59",
            "timezone": settings.report_timezone,
            "comparison_start": previous_day,
            "comparison_end": previous_day,
        },
        "source_tables": source_tables,
        "formulas": formulas,
        "scope": scope_label,
        "notes": [
            "统计时间窗口为报告日期对应自然日 00:00:00–23:59:59；环比基线为上一自然日同口径指标。",
            "全部指标来自只读 SQL；风险数剔除“无重大风险/无风险/无/无异常/正常/none/N/A/na/null/-”等占位项。",
            "补交按已提交日报的 create_time 自然日是否晚于 report_date 判断；未提交名单按 user_id 升序。",
        ],
    }
    metric_values: dict[str, Any] = {}
    for metric in metrics:
        key = str(metric.get("metric_key"))
        value = metric.get("value")
        metric_values[key] = len(value) if isinstance(value, list) else value
    due = metric_values.get("due_count", 0)
    submitted = metric_values.get("submitted_count", 0)
    unsubmitted = metric_values.get("unsubmitted_count", 0)
    rate = metric_values.get("submission_rate", 0)
    supplement = metric_values.get("supplement_count", 0)
    risk = metric_values.get("risk_count", 0)
    highlights = [
        f"应交 {due} 人，已提交 {submitted} 人，未提交 {unsubmitted} 人；提交率 {rate}%。"
    ]
    if supplement:
        highlights.append(f"其中补交 {supplement} 人。")
    if risk:
        highlights.append(f"共识别风险 {risk} 条，请结合校验与告警关注。")
    validation = result["validation"]
    if validation.get("warnings"):
        highlights.append(f"存在 {len(validation['warnings'])} 条校验警告，请查看校验与告警。")
    if validation.get("alerts"):
        highlights.append(f"存在 {len(validation['alerts'])} 条指标告警，请查看校验与告警。")
    header = {
        "title": title,
        "subtitle": subtitle,
        "report_type": "daily_summary",
        "report_type_label": REPORT_TYPE_LABELS["daily_summary"],
        "report_date": day.isoformat(),
        "period_start": day.isoformat(),
        "period_end": day.isoformat(),
        "department_scope": scope,
        "scope_label": scope_label,
        "generated_at": generated_at,
        "generated_by": generated_by,
        "generated_by_name": generated_by_name,
        "footer": footer,
        "template": template,
        "sql_caliber": caliber,
    }
    content = {
        "header": header,
        "summary": {
            "metric_values": metric_values,
            "metrics": metrics,
            "highlights": highlights,
        },
        "validation": validation,
    }
    snapshot = {
        "schema_version": SNAPSHOT_VERSION,
        "generated_at": generated_at,
        "report_date": result["report_date"],
        "previous_date": result["previous_date"],
        "metrics": metrics,
        "validation": validation,
        "sql_caliber": caliber,
    }
    html_text = build_report_html(content)
    return {
        "title": title,
        "content": content,
        "html": html_text,
        "snapshot": snapshot,
        "period_start": day,
        "period_end": day,
    }


def _build_report_payload(
    cur: Any,
    report_type: str,
    day: date,
    settings: Settings,
    *,
    template_config: dict[str, str] | None,
    scope: str | None,
    generated_by: int | None,
    generated_by_name: str,
) -> dict[str, Any]:
    if report_type == "daily_summary":
        return _build_daily_payload(
            cur,
            day,
            settings,
            template_config=template_config,
            scope=scope,
            generated_by=generated_by,
            generated_by_name=generated_by_name,
        )
    raise ReportServiceError(
        CODE_PARAM,
        "该报告类型暂未接入自动生成（当前仅 daily_summary）",
        {"report_type": report_type, "implemented": sorted(IMPLEMENTED_TYPES)},
    )


def _insert_report_row(
    cur: Any,
    *,
    report_type: str,
    report_title: str,
    report_content: Any = None,
    report_html: Any = None,
    period_start: Any = None,
    period_end: Any = None,
    generated_by: int | None = None,
    status: str = "completed",
    error_message: str | None = None,
    sql_stats: Any = None,
    version_no: int = 0,
    is_formal: int = 0,
    is_current: int = 0,
    source_report_id: int | None = None,
    trigger_source: str = "manual_preview",
    schedule_id: int | None = None,
    template_config: dict[str, str] | None = None,
    department_scope: str | None = None,
    confirmed_by: int | None = None,
    confirmed_at: Any = None,
    notification_status: str | None = None,
    notification_error: str | None = None,
) -> int:
    cur.execute(
        INSERT_REPORT_SQL,
        (
            report_type,
            report_title[:255],
            json.dumps(report_content, ensure_ascii=False, default=str)
            if report_content is not None
            else None,
            report_html,
            period_start,
            period_end,
            generated_by,
            status,
            error_message,
            json.dumps(sql_stats, ensure_ascii=False, default=str)
            if sql_stats is not None
            else None,
            int(version_no),
            int(is_formal),
            int(is_current),
            source_report_id,
            trigger_source,
            schedule_id,
            json.dumps(template_config, ensure_ascii=False) if template_config else None,
            department_scope,
            confirmed_by,
            confirmed_at,
            notification_status,
            notification_error,
        ),
    )
    return int(cur.lastrowid)


def _create_generation(
    settings: Settings,
    *,
    report_type: str,
    day: date,
    template_config: dict[str, str] | None,
    scope: str | None,
    generated_by: int | None,
    generated_by_name: str,
    source_report_id: int | None,
    schedule_id: int | None,
    trigger_source: str,
    formal: bool,
    confirmed_by: int | None,
    recipients: list[int],
) -> dict[str, Any]:
    """成功则插入 completed 草稿/正式版；失败写 failed 行 + 告警后抛 4001/5000。"""
    fallback_title = (template_config or {}).get("title") or _default_title(report_type, day)
    try:
        with db_cursor(settings) as cur:
            built = _build_report_payload(
                cur,
                report_type,
                day,
                settings,
                template_config=template_config,
                scope=scope,
                generated_by=generated_by,
                generated_by_name=generated_by_name,
            )
            title = str(built["title"])[:255]
            period_start = built["period_start"]
            period_end = built["period_end"]
            version_no = 0
            is_formal = 0
            is_current = 0
            confirmed_at = None
            if formal:
                version_no = _next_version(cur, report_type, period_start, period_end, scope)
                _demote_current(cur, report_type, period_start, period_end, scope)
                is_formal = 1
                is_current = 1
                confirmed_at = datetime.now()
            report_id = _insert_report_row(
                cur,
                report_type=report_type,
                report_title=title,
                report_content=built["content"],
                report_html=built["html"],
                period_start=period_start,
                period_end=period_end,
                generated_by=generated_by,
                status="completed",
                sql_stats=built["snapshot"],
                version_no=version_no,
                is_formal=is_formal,
                is_current=is_current,
                source_report_id=source_report_id,
                trigger_source=trigger_source,
                schedule_id=schedule_id,
                template_config=template_config,
                department_scope=scope,
                confirmed_by=confirmed_by if formal else None,
                confirmed_at=confirmed_at,
            )
        with db_cursor(settings) as cur:
            row = _select_report(cur, report_id)
            if not row:
                raise ReportServiceError(CODE_INTERNAL, "报告写入后读取失败", {"report_id": report_id})
            return _decode_report_row(row, include_html=True, include_stats=True)
    except Exception as exc:  # noqa: BLE001 - persist failed generation before surfacing
        if isinstance(exc, ReportServiceError):
            code = exc.code
            message = exc.message
            detail = exc.message
            if exc.data is not None:
                try:
                    detail = f"{exc.message}：{json.dumps(exc.data, ensure_ascii=False, default=str)}"
                except Exception:  # noqa: BLE001
                    detail = f"{exc.message}：{exc.data}"
        else:
            code = CODE_INTERNAL
            message = "报告生成失败，已记录失败并告警"
            detail = f"{type(exc).__name__}: {exc}"
        logger.warning(
            "report generation failed | type=%s day=%s trigger=%s error=%s",
            report_type,
            day.isoformat(),
            trigger_source,
            _truncate(detail, 400),
        )
        failed_id: int | None = None
        try:
            with db_cursor(settings) as cur:
                failed_id = _insert_report_row(
                    cur,
                    report_type=report_type,
                    report_title=fallback_title,
                    period_start=day,
                    period_end=day,
                    generated_by=generated_by,
                    status="failed",
                    error_message=detail,
                    version_no=0,
                    is_formal=0,
                    is_current=0,
                    source_report_id=source_report_id,
                    trigger_source=trigger_source,
                    schedule_id=schedule_id,
                    template_config=template_config,
                    department_scope=scope,
                )
        except Exception as insert_exc:  # noqa: BLE001
            logger.exception("failed to persist failed report row: %s", type(insert_exc).__name__)
            raise ReportServiceError(
                code,
                message,
                {
                    "report_id": None,
                    "status": "failed",
                    "error_message": detail,
                    "notification_status": "failed",
                    "notification_error": "失败报告落库失败，未能继续告警",
                },
            ) from exc
        notify = notify_report_failure(
            settings,
            report_id=failed_id,
            report_title=fallback_title,
            error_message=detail,
            recipients=recipients,
        )
        try:
            with db_cursor(settings) as cur:
                cur.execute(
                    "UPDATE report_generation SET notification_status = %s, notification_error = %s WHERE id = %s",
                    (
                        notify.get("status", "failed"),
                        _truncate(notify.get("error") or "", 500) or None,
                        failed_id,
                    ),
                )
        except Exception:  # noqa: BLE001
            logger.exception("failed to persist report notification status for id=%s", failed_id)
        raise ReportServiceError(
            code,
            message,
            {
                "report_id": failed_id,
                "status": "failed",
                "error_message": detail,
                "notification_status": notify.get("status", "failed"),
                "notification_error": notify.get("error"),
                "notification_results": notify.get("results", []),
            },
        ) from exc


# ---------------------------------------------------------------------------
# report workflows
# ---------------------------------------------------------------------------


def _normalize_implemented_request(
    actor: Actor, report_type: str, scope_value: Any
) -> str | None:
    if report_type not in REPORT_TYPES:
        raise ReportServiceError(
            CODE_PARAM, "不支持的 report_type", {"report_type": report_type, "allowed": list(REPORT_TYPES)}
        )
    scope = normalize_scope(scope_value)
    if not can_generate_report(actor, report_type, scope):
        raise ReportServiceError(
            CODE_FORBIDDEN,
            "当前账号无权在该范围生成/重跑此类型报告",
            {
                "user_id": actor.id,
                "role_code": actor.role_code,
                "report_type": report_type,
                "department_scope": scope,
            },
        )
    if report_type not in IMPLEMENTED_TYPES:
        raise ReportServiceError(
            CODE_PARAM,
            "该报告类型暂未接入自动生成（当前仅 daily_summary）",
            {"report_type": report_type, "implemented": sorted(IMPLEMENTED_TYPES)},
        )
    if report_type == "daily_summary" and scope is not None:
        raise ReportServiceError(
            CODE_PARAM,
            "daily_summary 当前仅支持全公司口径，department_scope 请留空",
            {"report_type": report_type, "department_scope": scope},
        )
    return scope


def preview_report(
    settings: Settings,
    actor: Actor,
    payload: ReportPreviewRequest,
) -> dict[str, Any]:
    """生成预览草稿（不正式、不当前），返回 report_id 供确认归档。"""
    report_type = payload.report_type
    scope = _normalize_implemented_request(actor, report_type, payload.department_scope)
    day = _as_date(payload.report_date)
    template = _template_dict(payload.template_config)
    return _create_generation(
        settings,
        report_type=report_type,
        day=day,
        template_config=template,
        scope=scope,
        generated_by=actor.id,
        generated_by_name=actor.real_name,
        source_report_id=None,
        schedule_id=None,
        trigger_source="manual_preview",
        formal=False,
        confirmed_by=None,
        recipients=[actor.id],
    )


def rerun_report(
    settings: Settings,
    actor: Actor,
    source_report_id: int,
    template_config: Any = None,
) -> dict[str, Any]:
    """基于已有报告同周期/同范围重跑，生成新预览草稿并保留来源关系。"""
    with db_cursor(settings) as cur:
        source = _select_report(cur, source_report_id)
    if not source:
        raise ReportServiceError(CODE_PARAM, "报告不存在", {"report_id": source_report_id})
    if not can_access_report(actor, source, "view"):
        raise ReportServiceError(
            CODE_FORBIDDEN,
            "当前账号无权查看该报告，不能重跑",
            {"user_id": actor.id, "report_id": source_report_id},
        )
    report_type = str(source["report_type"])
    scope = _normalize_implemented_request(actor, report_type, source.get("department_scope"))
    if source.get("period_start") is None:
        raise ReportServiceError(CODE_PARAM, "来源报告缺少统计周期，不能重跑")
    day = _as_date(source["period_start"])
    if template_config is not None:
        template = _template_dict(template_config)
    else:
        template = _template_dict(_json_cell(source.get("template_config")))
    return _create_generation(
        settings,
        report_type=report_type,
        day=day,
        template_config=template,
        scope=scope,
        generated_by=actor.id,
        generated_by_name=actor.real_name,
        source_report_id=source_report_id,
        schedule_id=None,
        trigger_source="manual_rerun",
        formal=False,
        confirmed_by=None,
        recipients=[actor.id],
    )


def confirm_report(settings: Settings, actor: Actor, report_id: int) -> dict[str, Any]:
    """预览草稿 → 正式当前版本；同一口径的历史正式版保留但 is_current=0。"""
    with db_cursor(settings) as cur:
        row = _select_report(cur, report_id, for_update=True)
        if not row:
            raise ReportServiceError(CODE_PARAM, "报告不存在", {"report_id": report_id})
        if not can_access_report(actor, row, "confirm"):
            raise ReportServiceError(
                CODE_FORBIDDEN,
                "当前账号无权确认归档该报告",
                {"user_id": actor.id, "report_id": report_id},
            )
        scope = normalize_scope(row.get("department_scope"))
        if not can_generate_report(actor, str(row.get("report_type")), scope):
            raise ReportServiceError(
                CODE_FORBIDDEN,
                "当前账号无权归档该报告",
                {"user_id": actor.id, "report_id": report_id},
            )
        if row.get("status") != "completed":
            raise ReportServiceError(
                CODE_PARAM,
                "只有已完成生成的预览草稿可确认归档",
                {"report_id": report_id, "status": row.get("status")},
            )
        if int(row.get("is_formal") or 0) == 1:
            raise ReportServiceError(
                CODE_PARAM, "该报告已归档，无需重复确认", {"report_id": report_id}
            )
        if row.get("period_start") is None or row.get("period_end") is None:
            raise ReportServiceError(CODE_PARAM, "报告缺少统计周期，不能归档", {"report_id": report_id})
        next_version = _next_version(
            cur, str(row["report_type"]), row["period_start"], row["period_end"], scope
        )
        _demote_current(
            cur, str(row["report_type"]), row["period_start"], row["period_end"], scope, keep_id=report_id
        )
        cur.execute(
            "UPDATE report_generation SET version_no = %s, is_formal = 1, is_current = 1, "
            "confirmed_by = %s, confirmed_at = NOW() WHERE id = %s",
            (next_version, actor.id, report_id),
        )
    return get_report_detail(settings, actor, report_id)


def list_reports(
    settings: Settings,
    actor: Actor,
    *,
    report_type: str | None = None,
    status: str | None = None,
    is_formal: int | None = None,
    is_current: int | None = None,
    department_scope: str | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    if page < 1 or page_size < 1 or page_size > 100:
        raise ReportServiceError(CODE_PARAM, "page 必须 >=1，page_size 必须在 1~100 之间")
    if report_type is not None and report_type not in REPORT_TYPES:
        raise ReportServiceError(CODE_PARAM, "不支持的 report_type", {"report_type": report_type})
    if status is not None and status not in REPORT_STATUSES:
        raise ReportServiceError(CODE_PARAM, "不支持的 status", {"allowed": list(REPORT_STATUSES)})
    if is_formal is not None and is_formal not in (0, 1):
        raise ReportServiceError(CODE_PARAM, "is_formal 只能是 0 或 1")
    if is_current is not None and is_current not in (0, 1):
        raise ReportServiceError(CODE_PARAM, "is_current 只能是 0 或 1")
    clauses: list[str] = ["1=1"]
    params: list[Any] = []
    if actor.is_admin:
        pass
    elif actor.is_manager:
        allowed = tuple(sorted(MANAGER_REPORT_TYPES))
        clauses.append(f"report_type IN ({','.join(['%s'] * len(allowed))})")
        params.extend(allowed)
        if actor.department:
            clauses.append("(department_scope IS NULL OR department_scope = %s)")
            params.append(actor.department)
        else:
            clauses.append("department_scope IS NULL")
    elif actor.role_code == "team_leader":
        allowed_types = sorted(TEAM_LEADER_DEPARTMENT_TYPES.get(actor.department or "", ()))
        if not allowed_types:
            raise ReportServiceError(CODE_FORBIDDEN, "当前部门/角色无权查看报告")
        clauses.append(f"report_type IN ({','.join(['%s'] * len(allowed_types))})")
        params.extend(allowed_types)
        clauses.append("department_scope = %s")
        params.append(actor.department)
        clauses.append("is_formal = 1 AND is_current = 1")
    else:
        raise ReportServiceError(CODE_FORBIDDEN, "当前账号无权查看内部报告")
    if report_type is not None:
        clauses.append("report_type = %s")
        params.append(report_type)
    if status is not None:
        clauses.append("status = %s")
        params.append(status)
    if is_formal is not None:
        clauses.append("is_formal = %s")
        params.append(int(is_formal))
    if is_current is not None:
        clauses.append("is_current = %s")
        params.append(int(is_current))
    if department_scope is not None:
        scope_filter = normalize_scope(department_scope)
        if scope_filter is None:
            clauses.append("department_scope IS NULL")
        else:
            clauses.append("department_scope = %s")
            params.append(scope_filter)
    if start_date is not None:
        clauses.append("period_start >= %s")
        params.append(_as_date(start_date))
    if end_date is not None:
        clauses.append("period_end <= %s")
        params.append(_as_date(end_date))
    if start_date is not None and end_date is not None and _as_date(start_date) > _as_date(end_date):
        raise ReportServiceError(CODE_PARAM, "start_date 不能晚于 end_date")
    where = " AND ".join(clauses)
    with db_cursor(settings) as cur:
        cur.execute(f"SELECT COUNT(*) AS total FROM report_generation WHERE {where}", tuple(params))
        row = cur.fetchone() or {}
        total = int(row.get("total") or 0)
        offset = (page - 1) * page_size
        cur.execute(
            f"{REPORT_SELECT} WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            tuple(params + [int(page_size), int(offset)]),
        )
        rows = cur.fetchall() or []
    items = [
        _decode_report_row(dict(row), include_html=False, include_stats=False) for row in rows
    ]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
    }


def get_report_detail(settings: Settings, actor: Actor, report_id: int) -> dict[str, Any]:
    with db_cursor(settings) as cur:
        row = _select_report(cur, report_id)
    if not row:
        raise ReportServiceError(CODE_PARAM, "报告不存在", {"report_id": report_id})
    if not can_access_report(actor, row, "view"):
        raise ReportServiceError(
            CODE_FORBIDDEN,
            "当前账号无权查看该报告",
            {"user_id": actor.id, "report_id": report_id},
        )
    detail = _decode_report_row(row, include_html=True, include_stats=True)
    scope = normalize_scope(row.get("department_scope"))
    report_type = str(row.get("report_type"))
    detail["permissions"] = {
        "can_view": True,
        "can_export": can_access_report(actor, row, "export")
        and row.get("status") == "completed"
        and int(row.get("is_formal") or 0) == 1
        and int(row.get("is_current") or 0) == 1,
        "can_confirm": can_access_report(actor, row, "confirm")
        and row.get("status") == "completed"
        and int(row.get("is_formal") or 0) == 0
        and report_type in IMPLEMENTED_TYPES,
        "can_rerun": can_generate_report(actor, report_type, scope)
        and report_type in IMPLEMENTED_TYPES
        and scope is None,
    }
    return detail


def export_report(
    settings: Settings, actor: Actor, report_id: int, export_format: str
) -> dict[str, Any]:
    """导出当前正式版本：pdf / xlsx（也接受 excel）。返回 bytes + 文件名。"""
    fmt = (export_format or "").strip().lower()
    if fmt == "excel":
        fmt = "xlsx"
    if fmt not in {"pdf", "xlsx"}:
        raise ReportServiceError(
            CODE_PARAM, "export_format 只支持 pdf / xlsx / excel", {"format": export_format}
        )
    with db_cursor(settings) as cur:
        row = _select_report(cur, report_id)
    if not row:
        raise ReportServiceError(CODE_PARAM, "报告不存在", {"report_id": report_id})
    if not can_access_report(actor, row, "export"):
        raise ReportServiceError(
            CODE_FORBIDDEN,
            "当前账号无权导出该报告",
            {"user_id": actor.id, "report_id": report_id},
        )
    if row.get("status") != "completed":
        raise ReportServiceError(CODE_PARAM, "报告未成功生成，不能导出", {"report_id": report_id})
    if int(row.get("is_formal") or 0) != 1 or int(row.get("is_current") or 0) != 1:
        raise ReportServiceError(
            CODE_PARAM,
            "只有当前正式版本可以导出；预览草稿请先确认归档，历史版本不可导出",
            {"report_id": report_id, "is_formal": bool(row.get("is_formal")), "is_current": bool(row.get("is_current"))},
        )
    detail = _decode_report_row(row, include_html=False, include_stats=False)
    content = detail.get("report_content")
    if not isinstance(content, dict):
        raise ReportServiceError(CODE_INTERNAL, "报告内容损坏，无法导出", {"report_id": report_id})
    try:
        if fmt == "pdf":
            data = build_report_pdf(content)
            media_type = "application/pdf"
        else:
            data = build_report_xlsx(content)
            media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    except Exception as exc:  # noqa: BLE001
        logger.exception("report export render failed id=%s fmt=%s", report_id, fmt)
        raise ReportServiceError(
            CODE_INTERNAL,
            "报告导出渲染失败，请稍后重试",
            {"report_id": report_id, "format": fmt},
        ) from exc
    period = str(row.get("period_start") or "")
    filename = f"junjie_report_{report_id}_{row.get('report_type')}_{period}.{fmt}"
    return {
        "content": data,
        "filename": filename,
        "media_type": media_type,
        "size": len(data),
        "report_id": report_id,
        "format": fmt,
    }


# ---------------------------------------------------------------------------
# schedule helpers and workflows
# ---------------------------------------------------------------------------


def _schedule_runnable(report_type: str, scope: str | None) -> bool:
    return report_type in IMPLEMENTED_TYPES and normalize_scope(scope) is None


def _cron_trigger(cron: str, settings: Settings) -> CronTrigger:
    try:
        trigger = CronTrigger.from_crontab(cron, timezone=_tz(settings))
        # ``from_crontab`` accepts some expressions that can never fire (for
        # example 31 February).  Reject them at write time instead of leaving
        # a schedule that silently never runs.
        if trigger.get_next_fire_time(None, datetime.now(_tz(settings))) is None:
            raise ValueError("Cron expression has no future fire time")
        return trigger
    except ReportServiceError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ReportServiceError(
            CODE_PARAM,
            "schedule_cron 不是合法的 5 段 Cron 表达式（分 时 日 月 周）",
            {"schedule_cron": cron, "detail": _truncate(str(exc), 200)},
        ) from exc


def _next_fire(cron: str, settings: Settings) -> str | None:
    try:
        trigger = _cron_trigger(cron, settings)
        next_time = trigger.get_next_fire_time(None, datetime.now(_tz(settings)))
        return next_time.isoformat() if next_time else None
    except ReportServiceError:
        return None


def _decode_schedule_row(row: dict[str, Any], settings: Settings) -> dict[str, Any]:
    data = _json_safe(dict(row))
    data["recipients"] = _json_cell(data.get("recipients")) or []
    data["template_config"] = _json_cell(data.get("template_config"))
    data["dashboard_config"] = _json_cell(data.get("dashboard_config"))
    data["config_kind"] = data.get("config_kind") or "report"
    try:
        data["status"] = int(data.get("status") or 0)
    except (TypeError, ValueError):
        pass
    scope = normalize_scope(data.get("department_scope"))
    report_type = str(data.get("report_type") or "")
    runnable = _schedule_runnable(report_type, scope)
    data["supported"] = runnable
    data["next_run_time"] = (
        _next_fire(str(data.get("schedule_cron") or ""), settings)
        if runnable and data.get("status") == 1
        else None
    )
    if report_type not in IMPLEMENTED_TYPES:
        data["supported_note"] = "该报告类型尚未接入自动生成（当前仅 daily_summary）"
    elif scope is not None:
        data["supported_note"] = "当前仅支持全公司口径调度（department_scope 必须为空）"
    else:
        data["supported_note"] = None
    return data


def _select_schedule(
    cur: Any, schedule_id: int, *, for_update: bool = False
) -> dict[str, Any] | None:
    sql = f"{SCHEDULE_SELECT} WHERE id = %s AND config_kind = 'report'"
    if for_update:
        sql += " FOR UPDATE"
    cur.execute(sql, (schedule_id,))
    return cur.fetchone()


def _validate_recipients(cur: Any, recipients: Any) -> list[int]:
    ids: list[int] = []
    for item in recipients or []:
        if isinstance(item, bool):
            raise ReportServiceError(CODE_PARAM, "recipients 必须为正整数 sys_user.id")
        try:
            uid = int(item)
        except (TypeError, ValueError) as exc:
            raise ReportServiceError(CODE_PARAM, "recipients 必须为正整数 sys_user.id") from exc
        if uid <= 0:
            raise ReportServiceError(CODE_PARAM, "recipients 必须为正整数 sys_user.id")
        if uid not in ids:
            ids.append(uid)
    if not ids:
        raise ReportServiceError(CODE_PARAM, "recipients 至少需要一个内部账号")
    placeholders = ",".join(["%s"] * len(ids))
    cur.execute(
        f"SELECT id, user_type, status FROM sys_user WHERE id IN ({placeholders})",
        tuple(ids),
    )
    rows = cur.fetchall() or []
    found = {int(row["id"]): row for row in rows}
    missing = [uid for uid in ids if uid not in found]
    if missing:
        raise ReportServiceError(
            CODE_PARAM, "recipients 包含不存在的用户", {"missing": missing, "recipients": ids}
        )
    invalid = [
        uid
        for uid in ids
        if str(found[uid].get("status")) != "normal"
        or str(found[uid].get("user_type")) not in {"employee", "admin"}
    ]
    if invalid:
        raise ReportServiceError(
            CODE_PARAM,
            "recipients 只能包含在职内部员工或管理员",
            {"invalid": invalid},
        )
    return ids


def _get_schedule_or_error(
    settings: Settings, actor: Actor, schedule_id: int
) -> dict[str, Any]:
    with db_cursor(settings) as cur:
        row = _select_schedule(cur, schedule_id)
    if not row:
        raise ReportServiceError(CODE_PARAM, "调度不存在", {"schedule_id": schedule_id})
    if not can_view_schedule(actor, row):
        raise ReportServiceError(
            CODE_FORBIDDEN,
            "当前账号无权查看该调度",
            {"user_id": actor.id, "schedule_id": schedule_id},
        )
    return _decode_schedule_row(row, settings)


def list_schedules(
    settings: Settings,
    actor: Actor,
    *,
    report_type: str | None = None,
    status: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    if page < 1 or page_size < 1 or page_size > 100:
        raise ReportServiceError(CODE_PARAM, "page 必须 >=1，page_size 必须在 1~100 之间")
    if report_type is not None and report_type not in REPORT_TYPES:
        raise ReportServiceError(CODE_PARAM, "不支持的 report_type", {"report_type": report_type})
    if status is not None and status not in SCHEDULE_STATUSES:
        raise ReportServiceError(CODE_PARAM, "status 只能是 0 或 1")
    if not actor.is_admin and not actor.is_manager:
        raise ReportServiceError(CODE_FORBIDDEN, "当前账号无权查看报告调度")
    clauses: list[str] = ["config_kind = 'report'"]
    params: list[Any] = []
    if actor.is_manager and not actor.is_admin:
        allowed = tuple(sorted(MANAGER_REPORT_TYPES))
        clauses.append(f"report_type IN ({','.join(['%s'] * len(allowed))})")
        params.extend(allowed)
        if actor.department:
            clauses.append("(department_scope IS NULL OR department_scope = %s)")
            params.append(actor.department)
        else:
            clauses.append("department_scope IS NULL")
    if report_type is not None:
        clauses.append("report_type = %s")
        params.append(report_type)
    if status is not None:
        clauses.append("status = %s")
        params.append(int(status))
    where = " AND ".join(clauses)
    offset = (page - 1) * page_size
    with db_cursor(settings) as cur:
        cur.execute(f"SELECT COUNT(*) AS total FROM report_schedule WHERE {where}", tuple(params))
        row = cur.fetchone() or {}
        total = int(row.get("total") or 0)
        cur.execute(
            f"{SCHEDULE_SELECT} WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            tuple(params + [int(page_size), int(offset)]),
        )
        rows = cur.fetchall() or []
    return {
        "items": [_decode_schedule_row(dict(row), settings) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
    }


def get_schedule(settings: Settings, actor: Actor, schedule_id: int) -> dict[str, Any]:
    return _get_schedule_or_error(settings, actor, schedule_id)


def create_schedule(
    settings: Settings, actor: Actor, payload: ScheduleCreateRequest
) -> dict[str, Any]:
    if not can_modify_schedule(actor, None):
        raise ReportServiceError(CODE_FORBIDDEN, "当前账号无权创建报告调度")
    report_type = payload.report_type
    cron = payload.schedule_cron.strip()
    _cron_trigger(cron, settings)
    scope = normalize_scope(payload.department_scope)
    if not can_modify_schedule(actor, {"report_type": report_type, "department_scope": scope}):
        raise ReportServiceError(
            CODE_FORBIDDEN,
            "当前账号无权对该报告类型或数据范围创建调度",
            {
                "user_id": actor.id,
                "role_code": actor.role_code,
                "report_type": report_type,
                "department_scope": scope,
            },
        )
    if not actor.is_admin and scope is not None and scope != actor.department:
        raise ReportServiceError(
            CODE_FORBIDDEN, "经理只能创建全公司或本部门范围的调度", {"department_scope": scope}
        )
    if report_type == "daily_summary" and scope is not None:
        raise ReportServiceError(
            CODE_PARAM,
            "daily_summary 当前仅支持全公司口径，department_scope 请留空",
            {"report_type": report_type, "department_scope": scope},
        )
    template = _template_dict(payload.template_config)
    schedule_name = (payload.schedule_name or "").strip() or f"{REPORT_TYPE_LABELS[report_type]}定时任务"
    with db_cursor(settings) as cur:
        if scope is not None:
            validate_department_scope(cur, scope)
        recipients = _validate_recipients(cur, payload.recipients)
        cur.execute(
            "INSERT INTO report_schedule "
            "(report_type, schedule_name, schedule_cron, recipients, status, template_config, department_scope) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                report_type,
                schedule_name[:128],
                cron,
                json.dumps(recipients),
                int(payload.status),
                json.dumps(template, ensure_ascii=False) if template else None,
                scope,
            ),
        )
        schedule_id = int(cur.lastrowid)
    _reload_jobs_safely()
    return get_schedule(settings, actor, schedule_id)


def update_schedule(
    settings: Settings,
    actor: Actor,
    schedule_id: int,
    payload: ScheduleUpdateRequest,
) -> dict[str, Any]:
    fields = payload.model_dump(exclude_unset=True)
    if not fields:
        raise ReportServiceError(CODE_PARAM, "至少提供一个要修改的字段")
    with db_cursor(settings) as cur:
        row = _select_schedule(cur, schedule_id, for_update=True)
        if not row:
            raise ReportServiceError(CODE_PARAM, "调度不存在", {"schedule_id": schedule_id})
        if not can_modify_schedule(actor, row):
            raise ReportServiceError(
                CODE_FORBIDDEN,
                "当前账号无权修改该调度",
                {"user_id": actor.id, "schedule_id": schedule_id},
            )
        current = dict(row)
        resulting_type = str(current["report_type"])
        resulting_scope = normalize_scope(current.get("department_scope"))
        updates: list[str] = []
        params: list[Any] = []
        if "report_type" in fields:
            new_type = str(fields["report_type"])
            updates.append("report_type = %s")
            params.append(new_type)
            resulting_type = new_type
        if "schedule_name" in fields:
            name_val = fields["schedule_name"]
            name_text = str(name_val).strip() if name_val is not None else ""
            name_text = name_text or f"{REPORT_TYPE_LABELS[resulting_type]}定时任务"
            updates.append("schedule_name = %s")
            params.append(name_text[:128])
        if "schedule_cron" in fields:
            cron = str(fields["schedule_cron"]).strip()
            _cron_trigger(cron, settings)
            updates.append("schedule_cron = %s")
            params.append(cron)
        if "recipients" in fields:
            recipients = _validate_recipients(cur, fields["recipients"])
            updates.append("recipients = %s")
            params.append(json.dumps(recipients))
        if "status" in fields:
            updates.append("status = %s")
            params.append(int(fields["status"]))
        if "template_config" in fields:
            template = _template_dict(fields["template_config"])
            updates.append("template_config = %s")
            params.append(json.dumps(template, ensure_ascii=False) if template else None)
        if "department_scope" in fields:
            scope = normalize_scope(fields["department_scope"])
            if not actor.is_admin and scope is not None and scope != actor.department:
                raise ReportServiceError(
                    CODE_FORBIDDEN,
                    "经理只能把调度设置为全公司或本部门范围",
                    {"department_scope": scope},
                )
            if scope is not None:
                validate_department_scope(cur, scope)
            updates.append("department_scope = %s")
            params.append(scope)
            resulting_scope = scope
        if not actor.is_admin and resulting_scope is not None and resulting_scope != actor.department:
            raise ReportServiceError(CODE_FORBIDDEN, "经理不能把调度改为其他部门范围")
        if not can_modify_schedule(
            actor, {"report_type": resulting_type, "department_scope": resulting_scope}
        ):
            raise ReportServiceError(
                CODE_FORBIDDEN,
                "当前账号无权把调度改为该报告类型或数据范围",
                {
                    "user_id": actor.id,
                    "role_code": actor.role_code,
                    "report_type": resulting_type,
                    "department_scope": resulting_scope,
                },
            )
        if resulting_type == "daily_summary" and resulting_scope is not None:
            raise ReportServiceError(
                CODE_PARAM,
                "daily_summary 当前仅支持全公司口径，department_scope 必须为空",
                {"report_type": resulting_type, "department_scope": resulting_scope},
            )
        updates.append("update_time = NOW()")
        params.append(schedule_id)
        cur.execute(
            f"UPDATE report_schedule SET {', '.join(updates)} WHERE id = %s",
            tuple(params),
        )
    _reload_jobs_safely()
    return get_schedule(settings, actor, schedule_id)


def _reload_jobs_safely() -> None:
    try:
        from services.report_scheduler import reload_scheduler

        reload_scheduler()
    except Exception as exc:  # noqa: BLE001 - scheduler can be disabled/not started
        logger.warning("scheduler reload failed: %s: %s", type(exc).__name__, str(exc)[:200])


def execute_schedule(
    settings: Settings,
    schedule_id: int,
    *,
    actor: Actor | None = None,
) -> dict[str, Any]:
    """执行一个调度：生成正式当前版本；失败会写 failed 行并告警后抛出。"""
    with db_cursor(settings) as cur:
        row = _select_schedule(cur, schedule_id)
    if not row:
        raise ReportServiceError(CODE_PARAM, "调度不存在", {"schedule_id": schedule_id})
    report_type = str(row["report_type"])
    scope = normalize_scope(row.get("department_scope"))
    if not _schedule_runnable(report_type, scope):
        raise ReportServiceError(
            CODE_PARAM,
            "该调度暂不支持自动生成（当前仅 daily_summary 全公司口径）",
            {"schedule_id": schedule_id, "report_type": report_type, "department_scope": scope},
        )
    recipients = _validate_recipients_count(_json_cell(row.get("recipients")))
    if actor is not None:
        recipients = list(dict.fromkeys([*recipients, actor.id]))
    template = _template_dict(_json_cell(row.get("template_config")))
    trigger_source = "manual_schedule" if actor is not None else "scheduled"
    generated_by = actor.id if actor is not None else None
    generated_by_name = actor.real_name if actor is not None else "系统调度"
    try:
        detail = _create_generation(
            settings,
            report_type=report_type,
            day=_today(settings),
            template_config=template,
            scope=scope,
            generated_by=generated_by,
            generated_by_name=generated_by_name,
            source_report_id=None,
            schedule_id=schedule_id,
            trigger_source=trigger_source,
            formal=True,
            confirmed_by=actor.id if actor is not None else None,
            recipients=recipients,
        )
    finally:
        try:
            with db_cursor(settings) as cur:
                cur.execute(
                    "UPDATE report_schedule SET last_run_time = NOW() WHERE id = %s",
                    (schedule_id,),
                )
        except Exception:  # noqa: BLE001
            logger.exception("failed updating last_run_time for schedule id=%s", schedule_id)
    return detail


def _validate_recipients_count(value: Any) -> list[int]:
    recipients = value if isinstance(value, list) else []
    ids: list[int] = []
    for item in recipients:
        if isinstance(item, bool):
            continue
        try:
            uid = int(item)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in ids:
            ids.append(uid)
    if not ids:
        raise ReportServiceError(CODE_PARAM, "调度没有有效接收人，无法执行")
    return ids


def run_schedule_now(
    settings: Settings, actor: Actor, schedule_id: int
) -> dict[str, Any]:
    with db_cursor(settings) as cur:
        row = _select_schedule(cur, schedule_id)
    if not row:
        raise ReportServiceError(CODE_PARAM, "调度不存在", {"schedule_id": schedule_id})
    if not can_modify_schedule(actor, row):
        raise ReportServiceError(
            CODE_FORBIDDEN,
            "当前账号无权手动运行该调度",
            {"user_id": actor.id, "schedule_id": schedule_id},
        )
    report_type = str(row["report_type"])
    scope = normalize_scope(row.get("department_scope"))
    if not _schedule_runnable(report_type, scope):
        raise ReportServiceError(
            CODE_PARAM,
            "该调度暂不支持自动生成（当前仅 daily_summary 全公司口径）",
            {"schedule_id": schedule_id, "report_type": report_type, "department_scope": scope},
        )
    return execute_schedule(settings, schedule_id, actor=actor)


def require_actor(settings: Settings, user_id: int | None) -> Actor:
    """路由层辅助：缺少 X-User-Id 统一按无权限处理。"""
    if user_id is None:
        raise ReportServiceError(CODE_FORBIDDEN, "缺少 X-User-Id，无法确认操作人")
    return resolve_actor(settings, int(user_id))


def scheduler_status(settings: Settings) -> dict[str, Any]:
    try:
        from services.report_scheduler import get_scheduler_status

        return get_scheduler_status(settings)
    except Exception as exc:  # noqa: BLE001
        return {"enabled": settings.report_scheduler_enabled, "running": False, "error": type(exc).__name__}
