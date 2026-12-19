"""M5-07 智能报告数据底座 + M5-06 报告通用能力接口（挂载于 /api/junjie）。"""

from __future__ import annotations

import logging
import sys
from datetime import date
from pathlib import Path as FilePath

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response
from fastapi.responses import JSONResponse

# 复用 backend/shared 的统一鉴权；按文件位置定位，避免依赖启动目录。
_BACKEND_DIR = FilePath(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))
from shared.auth_client import verify_context  # noqa: E402

from common import CODE_INTERNAL, fail, ok
from config import Settings
from deps import get_settings
from schemas.report import (
    DailySummaryRequest,
    RerunReportRequest,
    ReportPreviewRequest,
    ScheduleCreateRequest,
    ScheduleUpdateRequest,
)
from services.report_permissions import Actor
from services.report_input_service import get_m5_02_input
from services.report_service import (
    ReportServiceError,
    generate_daily_summary,
    get_daily_metrics,
    get_daily_summary,
    get_drilldown,
)
from services.report_workflow import (
    confirm_report,
    create_schedule,
    export_report,
    get_report_detail,
    get_schedule,
    list_reports,
    list_schedules,
    preview_report,
    require_actor,
    rerun_report,
    run_schedule_now,
    update_schedule,
)

logger = logging.getLogger("junjie.report.router")

router = APIRouter(prefix="/report", tags=["M5-07 数据底座 / M5-06 报告通用能力"])


def _business_error(exc: ReportServiceError) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content=fail(exc.code, exc.message, exc.data),
    )


def _unexpected_error(exc: Exception, context: str) -> JSONResponse:
    logger.exception("%s failed: %s", context, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content=fail(CODE_INTERNAL, "智能报告服务失败，请稍后重试"),
    )


def get_report_actor(
    settings: Settings = Depends(get_settings),
    x_session_token: str = Header(
        default="",
        alias="X-Session-Token",
        description="统一登录会话令牌；由 shared.auth_client.verify_context 校验后取 identity.user_id",
    ),
) -> Actor:
    """身份只取统一登录上下文；再按 sys_user 校验内部启用账号。

    不读取 X-User-Id、body 或 query 中的身份字段。共享鉴权的 401/403/503
    由 main.py 的 HTTP 异常处理器转为统一失败信封并保留真实状态码；令牌有效
    但账号不存在、停用或非内部账号时，由 require_actor 抛业务拒绝。
    """
    context = verify_context(x_session_token, include_profile=False)
    identity = context.get("identity")
    user_id = identity.get("user_id") if isinstance(identity, dict) else None
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise HTTPException(status_code=503, detail="鉴权服务返回异常")
    return require_actor(settings, user_id)


# ---------------------------------------------------------------------------
# M5-07 原有只读指标与旧日报接口（保持兼容）
# ---------------------------------------------------------------------------


@router.get("/metrics/daily", summary="计算员工日报汇总（日）指标（只读）")
def daily_metrics(
    report_date: date = Query(
        ...,
        description="日报所属日期（YYYY-MM-DD）；环比基线为上一自然日",
        examples=["2026-11-02"],
    ),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(get_daily_metrics(settings, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001 - normalize to unified envelope
        return _unexpected_error(exc, "report daily metrics")


@router.get("/drilldown", summary="按指标同口径钻取原始只读记录")
def drilldown(
    metric_key: str = Query(
        ...,
        min_length=1,
        max_length=64,
        description="指标键：due_count / submitted_count / unsubmitted_count / supplement_count / submission_rate / risk_count / unsubmitted_list",
        examples=["unsubmitted_list"],
    ),
    report_date: date = Query(
        ...,
        description="日报所属日期（YYYY-MM-DD）",
        examples=["2026-11-02"],
    ),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(get_drilldown(settings, metric_key, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report drilldown")


@router.post("/daily-summary", summary="生成员工日报汇总（日）并留痕 sql_stats 快照（M5-07 兼容接口）")
def create_daily_summary(
    payload: DailySummaryRequest,
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(
            generate_daily_summary(
                settings, payload.report_date, payload.generated_by
            )
        )
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report daily summary")


@router.get("/daily-summary/{report_id}", summary="读取已留痕的日报汇总快照（M5-07 兼容接口）")
def daily_summary_detail(
    report_id: int = Path(..., ge=1, description="report_generation.id"),
    settings: Settings = Depends(get_settings),
):
    try:
        return ok(get_daily_summary(settings, report_id))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report daily summary detail")


@router.get(
    "/m5-02-input",
    summary="装配 M5-02 员工日报汇总（日）Dify 工作流输入（只读）",
)
def m5_02_dify_input(
    report_date: date = Query(
        ...,
        description="日报所属日期（YYYY-MM-DD）",
        examples=["2026-11-02"],
    ),
    settings: Settings = Depends(get_settings),
):
    """返回 date_range / sql_stats / reports_json / unsubmitted_count 四个字符串。"""
    try:
        return ok(get_m5_02_input(settings, report_date))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001 - normalize to unified envelope
        return _unexpected_error(exc, "report m5-02 dify input")


# ---------------------------------------------------------------------------
# M5-06 报告通用能力（草稿/归档/版本/重跑/导出）
# ---------------------------------------------------------------------------


@router.post("/preview", summary="生成报告预览草稿（不正式、不影响当前版本）")
def report_preview(
    payload: ReportPreviewRequest,
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(preview_report(settings, actor, payload))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report preview")


@router.post("/reports/{report_id}/rerun", summary="基于已有报告同周期/同范围重跑，生成新草稿")
def report_rerun(
    report_id: int = Path(..., ge=1),
    payload: RerunReportRequest | None = None,
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        template = payload.template_config if payload is not None else None
        return ok(rerun_report(settings, actor, report_id, template))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report rerun")


@router.post("/reports/{report_id}/confirm", summary="确认预览草稿为正式版本（分配版本号并切换当前版本）")
def report_confirm(
    report_id: int = Path(..., ge=1),
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(confirm_report(settings, actor, report_id))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report confirm")


@router.get("/reports", summary="分页查询报告（草稿/正式历史/当前版本），按角色与部门范围过滤")
def reports_list(
    report_type: str | None = Query(None, description="报告类型，默认全部可见类型"),
    status: str | None = Query(None, description="generating / completed / failed"),
    is_formal: int | None = Query(None, ge=0, le=1, description="0 草稿，1 正式"),
    is_current: int | None = Query(None, ge=0, le=1, description="0 历史/草稿，1 当前"),
    department_scope: str | None = Query(
        None, description="部门名称；传“全公司”等价于全公司口径（department_scope IS NULL）"
    ),
    start_date: date | None = Query(None, description="period_start >= start_date"),
    end_date: date | None = Query(None, description="period_end <= end_date"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(
            list_reports(
                settings,
                actor,
                report_type=report_type,
                status=status,
                is_formal=is_formal,
                is_current=is_current,
                department_scope=department_scope,
                start_date=start_date,
                end_date=end_date,
                page=page,
                page_size=page_size,
            )
        )
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report list")


@router.get("/reports/{report_id}", summary="报告详情：标题/内容/HTML/校验/SQL 统计与口径/版本/操作权限")
def report_detail(
    report_id: int = Path(..., ge=1),
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(get_report_detail(settings, actor, report_id))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report detail")


@router.get("/reports/{report_id}/export", summary="导出当前正式版本：?format=pdf|xlsx|excel")
def report_export(
    report_id: int = Path(..., ge=1),
    export_format: str | None = Query(
        None, alias="export_format", description="pdf / xlsx / excel；与 format 二选一，默认 pdf"
    ),
    format: str | None = Query(None, alias="format", description="pdf / xlsx / excel"),
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        result = export_report(settings, actor, report_id, export_format or format or "pdf")
        filename = result["filename"]
        headers = {
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Report-Id": str(result["report_id"]),
            "X-Report-Format": result["format"],
        }
        return Response(
            content=result["content"], media_type=result["media_type"], headers=headers
        )
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report export")


# ---------------------------------------------------------------------------
# M5-06 报告调度
# ---------------------------------------------------------------------------


@router.get("/schedules", summary="分页查询报告调度（管理员/经理；经理仅本部门或全公司类型）")
def schedules_list(
    report_type: str | None = Query(None),
    status: int | None = Query(None, ge=0, le=1, description="0 暂停，1 启用"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(
            list_schedules(
                settings,
                actor,
                report_type=report_type,
                status=status,
                page=page,
                page_size=page_size,
            )
        )
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report schedules list")


@router.post("/schedules", summary="创建报告定时任务（5 段 Cron；启用时自动注册 APScheduler）")
def schedule_create(
    payload: ScheduleCreateRequest,
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(create_schedule(settings, actor, payload))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report schedule create")


@router.get("/schedules/{schedule_id}", summary="查询单个报告调度")
def schedule_detail(
    schedule_id: int = Path(..., ge=1),
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(get_schedule(settings, actor, schedule_id))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report schedule detail")


@router.patch("/schedules/{schedule_id}", summary="修改报告调度（Cron/状态/接收人/模板/类型/范围）")
def schedule_update(
    schedule_id: int = Path(..., ge=1),
    payload: ScheduleUpdateRequest = ...,
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(update_schedule(settings, actor, schedule_id, payload))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report schedule update")


@router.post("/schedules/{schedule_id}/run", summary="立即运行一次启用/暂停的报告调度（生成正式当前版本）")
def schedule_run_now(
    schedule_id: int = Path(..., ge=1),
    settings: Settings = Depends(get_settings),
    actor: Actor = Depends(get_report_actor),
):
    try:
        return ok(run_schedule_now(settings, actor, schedule_id))
    except ReportServiceError as exc:
        return _business_error(exc)
    except Exception as exc:  # noqa: BLE001
        return _unexpected_error(exc, "report schedule run now")
