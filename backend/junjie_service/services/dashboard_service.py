"""M5-08 看板配置读写与指标看板查询。

看板配置存放在 report_schedule 中，用 config_kind='dashboard' 与真实调度隔离；
调度器/调度接口只处理 config_kind='report'。写配置前必须通过注册表校验，
可用 /m5-08/dashboards/preview 预览而不落库。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from config import Settings
from db import db_cursor
from schemas.report_dashboard import DashboardConfig
from services.report_permissions import Actor, MANAGER_REPORT_TYPES
from services.report_registry import (
    REGISTRY_SCHEMA_VERSION,
    evaluate_metrics,
    get_metric,
)
from services.report_service import ReportServiceError

CODE_PARAM = 4001
CODE_FORBIDDEN = 4003
DASHBOARD_SCHEMA_VERSION = "junjie.m5-08.dashboard.v1"

_DASHBOARD_COLUMNS = """
id, report_type, schedule_name, schedule_cron, recipients, status,
last_run_time, template_config, department_scope, config_kind,
dashboard_config, create_time, update_time
""".strip()


def _json_cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            return value
    return value


def _require_admin(actor: Actor) -> None:
    if not actor.is_admin:
        raise ReportServiceError(CODE_FORBIDDEN, "仅管理员可以创建或修改看板配置")


def _require_view(actor: Actor, report_type: str) -> None:
    if actor.is_admin:
        return
    if actor.is_manager and report_type in MANAGER_REPORT_TYPES:
        return
    raise ReportServiceError(CODE_FORBIDDEN, "当前账号无权查看看板")


def _validated_config(payload: DashboardConfig) -> dict[str, Any]:
    """校验 widget 的指标都在注册表且属于看板 report_type。"""
    data = payload.model_dump(mode="json")
    for widget in data["widgets"]:
        spec = get_metric(widget["metric_key"])
        if spec.report_type != data["report_type"]:
            raise ReportServiceError(
                CODE_PARAM,
                "看板 widget 的 metric_key 与 report_type 不匹配",
                {
                    "widget_id": widget["widget_id"],
                    "metric_key": widget["metric_key"],
                    "metric_report_type": spec.report_type,
                    "report_type": data["report_type"],
                },
            )
    data["schema_version"] = DASHBOARD_SCHEMA_VERSION
    data["registry_schema_version"] = REGISTRY_SCHEMA_VERSION
    return data


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    config = _json_cell(row.get("dashboard_config"))
    row["dashboard_config"] = config if isinstance(config, dict) else {}
    row["is_dashboard"] = row.get("config_kind") == "dashboard"
    row["status"] = int(row.get("status") or 0)
    return row


def preview_dashboard(settings: Settings, actor: Actor, payload: DashboardConfig) -> dict[str, Any]:
    _require_admin(actor)
    config = _validated_config(payload)
    metrics = []
    for widget in config["widgets"]:
        spec = get_metric(widget["metric_key"])
        meta = spec.public()
        meta["widget_id"] = widget["widget_id"]
        meta["widget_title"] = widget["title"]
        meta["chart_type"] = widget["chart_type"]
        metrics.append(meta)
    return {
        "persisted": False,
        "confirmed": False,
        "requires_confirmation": True,
        "config": config,
        "widget_metrics": metrics,
        "next_action": "确认配置后调用 POST /api/junjie/report/m5-08/dashboards 保存",
    }


def create_dashboard(settings: Settings, actor: Actor, payload: DashboardConfig) -> dict[str, Any]:
    _require_admin(actor)
    config = _validated_config(payload)
    with db_cursor(settings) as cur:
        cur.execute(
            """
            INSERT INTO report_schedule
                (report_type, schedule_name, schedule_cron, recipients, status,
                 template_config, department_scope, config_kind, dashboard_config)
            VALUES (%s, %s, '', %s, 1, NULL, NULL, 'dashboard', %s)
            """,
            (
                config["report_type"],
                config["title"],
                json.dumps([actor.id], ensure_ascii=False),
                json.dumps(config, ensure_ascii=False),
            ),
        )
        dashboard_id = int(cur.lastrowid)
        cur.execute(
            f"SELECT {_DASHBOARD_COLUMNS} FROM report_schedule WHERE id = %s AND config_kind = 'dashboard'",
            (dashboard_id,),
        )
        row = cur.fetchone()
    return _decode_row(row)


def _get_dashboard_row(cur: Any, dashboard_id: int, *, for_update: bool = False) -> dict[str, Any] | None:
    sql = f"SELECT {_DASHBOARD_COLUMNS} FROM report_schedule WHERE id = %s AND config_kind = 'dashboard'"
    if for_update:
        sql += " FOR UPDATE"
    cur.execute(sql, (dashboard_id,))
    return cur.fetchone()


def get_dashboard(settings: Settings, actor: Actor, dashboard_id: int) -> dict[str, Any]:
    with db_cursor(settings) as cur:
        row = _get_dashboard_row(cur, int(dashboard_id))
    if not row:
        raise ReportServiceError(CODE_PARAM, "看板不存在", {"dashboard_id": dashboard_id})
    item = _decode_row(row)
    _require_view(actor, item["report_type"])
    return item


def list_dashboards(
    settings: Settings,
    actor: Actor,
    *,
    report_type: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    if page < 1 or page_size < 1 or page_size > 100:
        raise ReportServiceError(CODE_PARAM, "page 必须 >=1，page_size 必须在 1~100 之间")
    if report_type is not None:
        if report_type not in {"customer_ops", "weekly_summary", "complaint_weekly", "psych_weekly"}:
            raise ReportServiceError(CODE_PARAM, "不支持的 report_type", {"report_type": report_type})
    if not actor.is_admin and not actor.is_manager:
        raise ReportServiceError(CODE_FORBIDDEN, "当前账号无权查看看板")
    clauses: list[str] = ["config_kind = 'dashboard'"]
    params: list[Any] = []
    if actor.is_manager and not actor.is_admin:
        allowed = tuple(sorted(MANAGER_REPORT_TYPES))
        clauses.append(f"report_type IN ({','.join(['%s'] * len(allowed))})")
        params.extend(allowed)
    if report_type is not None:
        clauses.append("report_type = %s")
        params.append(report_type)
    where = " AND ".join(clauses)
    offset = (page - 1) * page_size
    with db_cursor(settings) as cur:
        cur.execute(f"SELECT COUNT(*) AS total FROM report_schedule WHERE {where}", tuple(params))
        total = int((cur.fetchone() or {}).get("total") or 0)
        cur.execute(
            f"SELECT {_DASHBOARD_COLUMNS} FROM report_schedule WHERE {where} ORDER BY id DESC LIMIT %s OFFSET %s",
            tuple(params + [int(page_size), int(offset)]),
        )
        rows = cur.fetchall() or []
    return {
        "items": [_decode_row(dict(row)) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
        # 当前看板身份只来自已校验的 Actor，供前端按真实登录角色显隐写操作。
        "viewer": {
            "id": actor.id,
            "real_name": actor.real_name,
            "department": actor.department,
            "role_code": actor.role_code,
        },
    }


def update_dashboard(
    settings: Settings, actor: Actor, dashboard_id: int, payload: DashboardConfig
) -> dict[str, Any]:
    _require_admin(actor)
    config = _validated_config(payload)
    with db_cursor(settings) as cur:
        row = _get_dashboard_row(cur, int(dashboard_id), for_update=True)
        if not row:
            raise ReportServiceError(CODE_PARAM, "看板不存在", {"dashboard_id": dashboard_id})
        cur.execute(
            """
            UPDATE report_schedule
            SET report_type = %s, schedule_name = %s, dashboard_config = %s, update_time = NOW()
            WHERE id = %s AND config_kind = 'dashboard'
            """,
            (
                config["report_type"],
                config["title"],
                json.dumps(config, ensure_ascii=False),
                int(dashboard_id),
            ),
        )
        cur.execute(
            f"SELECT {_DASHBOARD_COLUMNS} FROM report_schedule WHERE id = %s AND config_kind = 'dashboard'",
            (int(dashboard_id),),
        )
        updated = cur.fetchone()
    return _decode_row(updated)


def evaluate_dashboard(
    settings: Settings,
    actor: Actor,
    dashboard_id: int,
    report_date: Any = None,
) -> dict[str, Any]:
    dashboard = get_dashboard(settings, actor, dashboard_id)
    config = dashboard["dashboard_config"]
    if not isinstance(config, dict):
        raise ReportServiceError(CODE_PARAM, "看板配置为空或格式异常", {"dashboard_id": dashboard_id})
    report_type = dashboard["report_type"]
    widgets = config.get("widgets") or []
    metric_keys = [widget.get("metric_key") for widget in widgets if isinstance(widget, dict)]
    if not metric_keys:
        raise ReportServiceError(CODE_PARAM, "看板没有任何指标组件", {"dashboard_id": dashboard_id})
    evaluation = evaluate_metrics(settings, report_type, report_date, metric_keys)
    widget_by_key = {
        widget.get("metric_key"): widget
        for widget in widgets
        if isinstance(widget, dict)
    }
    for metric in evaluation["metrics"]:
        widget = widget_by_key.get(metric["metric_key"], {})
        metric["widget_id"] = widget.get("widget_id")
        metric["widget_title"] = widget.get("title")
        metric["chart_type"] = widget.get("chart_type", "number")
    return {
        "dashboard": {
            "id": dashboard["id"],
            "title": config.get("title") or dashboard.get("schedule_name"),
            "description": config.get("description", ""),
            "report_type": report_type,
            "widgets": widgets,
            "filters": config.get("filters", ["report_date"]),
            "refresh_interval_seconds": config.get("refresh_interval_seconds", 300),
        },
        "report_date": evaluation["report_date"],
        "period": evaluation["period"],
        "metrics": evaluation["metrics"],
        "refreshed_at": datetime.now(ZoneInfo(settings.report_timezone)).isoformat(timespec="seconds"),
    }


def list_dashboard_actors(settings: Settings) -> list[dict[str, Any]]:
    """列出可使用看板页面的演示身份（不返回凭证、联系方式等字段）。

    正式部署应由统一登录/网关确定操作人；本函数只用于本地演示身份切换。
    仅返回管理员、经理这些有看板查看资格的账号。
    """
    with db_cursor(settings) as cur:
        cur.execute(
            """
            SELECT u.id, u.real_name, u.department, r.role_code, r.role_name
            FROM sys_user u
            INNER JOIN sys_role r ON r.id = u.role_id
            WHERE u.status = 'normal'
              AND u.user_type IN ('admin', 'employee')
              AND r.status = 1
              AND r.role_code IN ('admin', 'manager')
            ORDER BY u.id ASC
            """
        )
        rows = cur.fetchall() or []
    return [
        {
            "id": int(row["id"]),
            "real_name": row["real_name"],
            "department": row["department"],
            "role_code": row["role_code"],
            "role_name": row["role_name"],
        }
        for row in rows
    ]


__all__ = [
    "DASHBOARD_SCHEMA_VERSION",
    "create_dashboard",
    "evaluate_dashboard",
    "get_dashboard",
    "list_dashboard_actors",
    "list_dashboards",
    "preview_dashboard",
    "update_dashboard",
]
