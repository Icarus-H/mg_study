"""junjie_service — M3-06 组织查询 + M5-07 数据底座 + M5-06 通用报告 + M5-02 输入装配.

Run from this directory:
    python -m uvicorn main:app --host 127.0.0.1 --port 8005
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from common import CODE_INTERNAL, CODE_PARAM, fail, ok
from config import Settings, load_settings
from db import ping_database
from routers.audit import router as audit_router
from routers.org import router as org_router
from routers.report import router as report_router
from routers.report_ext import router as report_ext_router
from services.report_service import ReportServiceError
from services.report_scheduler import (
    get_scheduler_status,
    shutdown_scheduler,
    start_scheduler,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("junjie.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    app.state.settings = settings
    database_ok = ping_database(settings)
    scheduler_started = start_scheduler(settings)
    logger.info(
        "junjie_service started | db=%s:%s/%s | db_ok=%s | scheduler_started=%s | modules=M3-06,M5-07,M5-06,M5-02,M5-08,M5-03,M5-05,M5-01,M5-04",
        settings.mysql_host,
        settings.mysql_port,
        settings.mysql_database,
        database_ok,
        scheduler_started,
    )
    try:
        yield
    finally:
        shutdown_scheduler()


app = FastAPI(
    title="教育服务系统 · junjie_service",
    description=(
        "M3-06 组织架构只读查询；M5-07 智能报告数据底座：统一 SQL 指标、"
        "数据质量校验、钻取与 sql_stats 快照留痕；M5-06 报告通用能力："
        "预览草稿、确认归档、版本管理、重跑、PDF/Excel 导出、APScheduler 定时调度与失败告警；"
        "M5-02 员工日报汇总（日）的只读 Dify 输入装配；M5-08 指标注册表、参数化只读 SQL 模板与看板配置；"
        "M5-03 周报、M5-05 投诉周报、M5-01 客户经营、M5-04 心理周报的只读取数/Dify 输入装配；"
        "M0-04 独立操作审计：仅 approved 放行并落库 ai_audit_log。"
    ),
    version="0.5.0",
    lifespan=lifespan,
)

app.include_router(org_router, prefix="/api/junjie")
app.include_router(audit_router, prefix="/api/junjie")
app.include_router(report_router, prefix="/api/junjie")
app.include_router(report_ext_router, prefix="/api/junjie")


@app.get("/", include_in_schema=False)
def service_index():
    return ok(
        {
            "service": "junjie_service",
            "modules": ["M3-06", "M5-07", "M5-06", "M5-02", "M5-08", "M5-03", "M5-05", "M5-01", "M5-04", "M0-04"],
            "version": "0.5.0",
            "docs": "/docs",
        }
    )


@app.get("/health", summary="服务与数据库健康检查")
def health(request: Request):
    settings: Settings = request.app.state.settings
    database_ok = ping_database(settings)
    try:
        scheduler = get_scheduler_status(settings)
    except Exception as exc:  # noqa: BLE001
        scheduler = {
            "enabled": settings.report_scheduler_enabled,
            "running": False,
            "error": type(exc).__name__,
        }
    data = {
        "service": "junjie_service",
        "version": "0.5.0",
        "modules": ["M3-06", "M5-07", "M5-06", "M5-02", "M5-08", "M5-03", "M5-05", "M5-01", "M5-04", "M0-04"],
        "database": database_ok,
        "report_scheduler": scheduler,
    }
    if database_ok:
        return ok(data)
    return JSONResponse(status_code=503, content=fail(CODE_INTERNAL, "数据库不可用", data))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", []))
        errors.append({"field": location, "message": str(error.get("msg", "参数不合法"))})
    return JSONResponse(
        status_code=200,
        content=fail(CODE_PARAM, "参数校验失败", {"errors": errors}),
    )


@app.exception_handler(ReportServiceError)
async def report_service_exception_handler(request: Request, exc: ReportServiceError):
    """依赖项（如统一会话令牌对应的账号校验）抛出的业务错误也返回统一信封。"""
    return JSONResponse(status_code=200, content=fail(exc.code, exc.message, exc.data))


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return JSONResponse(status_code=404, content=fail(CODE_PARAM, "接口不存在"))
    if exc.status_code == 405:
        return JSONResponse(status_code=405, content=fail(CODE_PARAM, "请求方法不允许"))
    return JSONResponse(status_code=exc.status_code, content=fail(CODE_INTERNAL, str(exc.detail)))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content=fail(CODE_INTERNAL, "服务内部错误"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8005, reload=False)
