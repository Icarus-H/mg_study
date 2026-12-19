"""M5-03 / M5-05 / M5-01 / M5-04 取数接口与 M5-08 指标注册表/看板接口。"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Depends, Path, Query

from common import ok
from config import Settings
from deps import get_settings
from routers.report import _business_error, _unexpected_error, get_report_actor
from schemas.report_dashboard import DashboardConfig, DashboardSummaryRequest
from services.dashboard_ai import generate_dashboard_summary, summary_available
from services.dashboard_service import (
    create_dashboard,
    evaluate_dashboard,
    get_dashboard,
    list_dashboard_actors,
    list_dashboards,
    preview_dashboard,
    update_dashboard,
)
from services.report_inputs_ext import (
    get_m5_01_input,
    get_m5_03_input,
    get_m5_04_input,
    get_m5_05_input,
    require_ext_input_access,
)
from services.report_permissions import Actor
from services.report_registry import (
    REGISTRY_SCHEMA_VERSION,
    evaluate_metrics,
    list_metrics,
)
from services.report_service import ReportServiceError

logger = logging.getLogger("junjie.report.ext_router")

router = APIRouter(prefix="/report", tags=["M5-08 指标注册表与看板 / M5 扩展取数"])


# ---------------------------------------------------------------------------
# M5-03 / M5-05 / M5-01 / M5-04 输入装配（只读）
# ---------------------------------------------------------------------------


@router.get("/m5-03-input", summary="装配 M5-03 员工日报周汇总 Dify 输入（只读）")
def m5_03_dify_input(
    report_date: date = Query(..., description="周内任意一天；按所在自然周统计（周一至周日）", examples=["2026-11-08"]),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    """返回 date_range / sql_stats / reports_json 三个字符串；需管理员或经理权限。"""
    try:
        require_ext_input_access(actor, "weekly_summary")
        return ok(get_m5_03_input(settings, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-03 dify input")


@router.get("/m5-05-input", summary="装配 M5-05 投诉周报 Dify 输入（只读，匿名化）")
def m5_05_dify_input(
    report_date: date = Query(..., description="周内任意一天；按所在自然周统计（周一至周日）", examples=["2026-11-29"]),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    """返回 date_range / sql_stats / complaints_json 三个字符串；需管理员或经理权限。"""
    try:
        require_ext_input_access(actor, "complaint_weekly")
        return ok(get_m5_05_input(settings, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-05 dify input")


@router.get("/m5-01-input", summary="装配 M5-01 客户经营月分析 Dify 输入（只读，脱敏）")
def m5_01_dify_input(
    report_date: date = Query(..., description="月内任意一天；按所在自然月统计", examples=["2026-11-18"]),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    """返回 date_range / sql_stats / customers_json 三个字符串；需管理员或经理权限。"""
    try:
        require_ext_input_access(actor, "customer_ops")
        return ok(get_m5_01_input(settings, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-01 dify input")


@router.get("/m5-04-input", summary="装配 M5-04 心理周报 Dify 输入（只读，严格匿名化）")
def m5_04_dify_input(
    report_date: date = Query(..., description="周内任意一天；按所在自然周统计（周一至周日）", examples=["2026-12-13"]),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    """返回 date_range / sql_stats / psych_records_json 三个字符串；需管理员或心理班主任权限。"""
    try:
        require_ext_input_access(actor, "psych_weekly")
        return ok(get_m5_04_input(settings, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-04 dify input")


# ---------------------------------------------------------------------------
# M5-08 指标注册表与只读评估
# ---------------------------------------------------------------------------


@router.get("/m5-08/metrics", summary="读取 M5-08 指标注册表（含静态参数化 SQL 模板）")
def m5_08_metrics(report_type: str | None = Query(default=None, description="customer_ops / weekly_summary / complaint_weekly / psych_weekly")):
    try:
        metrics = list_metrics(report_type)
        return ok(
            {
                "schema_version": REGISTRY_SCHEMA_VERSION,
                "total": len(metrics),
                "metrics": metrics,
            }
        )
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 metrics registry")


@router.get("/m5-08/metrics/evaluate", summary="按注册表只读执行指标 SQL 并返回口径与参数")
def m5_08_evaluate_metrics(
    report_type: str = Query(..., description="customer_ops / weekly_summary / complaint_weekly / psych_weekly"),
    report_date: date | None = Query(default=None, description="统计日期；自然月/自然周由引擎计算"),
    metric_keys: str | None = Query(default=None, description="可选，英文逗号分隔的注册指标键；缺省返回该报告类型全部指标"),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        require_ext_input_access(actor, report_type)
        return ok(evaluate_metrics(settings, report_type, report_date, metric_keys))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 metrics evaluate")


# ---------------------------------------------------------------------------
# M5-08 看板配置读写与数据查询
# ---------------------------------------------------------------------------


@router.get("/m5-08/workspace", summary="看板工作台初始化：可选演示身份与 AI 解读可用性")
def m5_08_dashboard_workspace(settings: Settings = Depends(get_settings)):
    try:
        return ok(
            {
                "actors": list_dashboard_actors(settings),
                "report_types": ["customer_ops", "weekly_summary", "complaint_weekly", "psych_weekly"],
                "chart_types": ["number", "line", "bar", "pie", "table"],
                "max_widgets": 24,
                "ai_summary_available": summary_available(settings),
                "auth_note": "受保护接口须携带 X-Session-Token，经统一鉴权确认会话后加载本人报告权限；不接受 X-User-Id 自报身份。",
            }
        )
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard workspace")


@router.post("/m5-08/dashboards/preview", summary="预览看板配置（校验指标与组件，不写库）")
def m5_08_dashboard_preview(
    payload: DashboardConfig,
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(preview_dashboard(settings, actor, payload))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard preview")


@router.post("/m5-08/dashboards", summary="确认保存看板配置（管理员；写入 report_schedule）")
def m5_08_dashboard_create(
    payload: DashboardConfig,
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(create_dashboard(settings, actor, payload))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard create")


@router.get("/m5-08/dashboards", summary="分页查看看板配置")
def m5_08_dashboard_list(
    report_type: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(
            list_dashboards(
                settings, actor, report_type=report_type, page=page, page_size=page_size
            )
        )
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard list")


@router.get("/m5-08/dashboards/{dashboard_id}", summary="读取单个看板配置")
def m5_08_dashboard_detail(
    dashboard_id: int = Path(..., ge=1),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(get_dashboard(settings, actor, dashboard_id))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard detail")


@router.put("/m5-08/dashboards/{dashboard_id}", summary="整体替换看板配置（管理员）")
def m5_08_dashboard_update(
    payload: DashboardConfig,
    dashboard_id: int = Path(..., ge=1),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(update_dashboard(settings, actor, dashboard_id, payload))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard update")


@router.get("/m5-08/dashboards/{dashboard_id}/data", summary="执行看板内注册指标并返回组件顺序与口径")
def m5_08_dashboard_data(
    dashboard_id: int = Path(..., ge=1),
    report_date: date | None = Query(default=None, description="统计日期；自然月/自然周由引擎计算"),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(evaluate_dashboard(settings, actor, dashboard_id, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard data")


@router.post("/m5-08/dashboards/{dashboard_id}/summary", summary="按需调用 Dify 生成看板 AI 解读（不写库）")
def m5_08_dashboard_summary(
    payload: DashboardSummaryRequest,
    dashboard_id: int = Path(..., ge=1),
    actor: Actor = Depends(get_report_actor),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(generate_dashboard_summary(settings, actor, dashboard_id, payload.report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report m5-08 dashboard summary")


__all__ = ["router"]
