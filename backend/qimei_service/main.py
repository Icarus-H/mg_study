"""齐镁（qimei）服务 FastAPI 入口。

启动（在 backend/qimei_service 目录下）：
    uvicorn main:app --host 0.0.0.0 --port 8006

环境变量与配置见 config.py / .env.example。
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from config import REPO_ROOT, settings
from db import SessionLocal
from exceptions import ApiError, fail, ok
from routers import (
    academic,
    auth,
    chat,
    document_ai,
    fees,
    life,
    lifecycle,
    meta,
    ops,
    progress,
    psych,
    risk,
    upsell,
    workspace,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("qimei")

API_PREFIX = "/api/qimei"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时自动补齐新表与字段，并可选执行一次定时提醒扫描。"""
    if settings.auto_migrate:
        from migrations import ensure_database, run_migrations

        ensure_database()
        run_migrations()
        logger.info("qimei migrations done")
    if settings.reminder_scan_on_startup:
        try:
            from services.academic_service import scan_reminders

            with SessionLocal() as db:
                result = scan_reminders(db)
            logger.info("startup reminder scan: %s", result)
        except Exception:  # pragma: no cover - 启动扫描失败不应阻塞服务
            logger.exception("startup reminder scan failed")
    # 后台定时任务：每日问候、打卡提醒、自定义/考试节点提醒、7 天沉默召回
    try:
        from services.scheduler_service import start_scheduler, stop_scheduler

        start_scheduler()
    except Exception:  # pragma: no cover
        logger.exception("scheduler start failed")
    yield
    try:
        from services.scheduler_service import stop_scheduler

        stop_scheduler()
    except Exception:  # pragma: no cover
        logger.exception("scheduler stop failed")


app = FastAPI(
    title="齐镁（qimei）学生服务",
    description="心理关怀 / 学业考务 / 进度追踪 / 生活支持 / 增值转化 / 高危预警",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    headers = {"WWW-Authenticate": "Bearer"} if exc.http_status == 401 else None
    return JSONResponse(
        status_code=exc.http_status,
        content=fail(exc.message, code=exc.code),
        headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    parts: list[str] = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(x) for x in err.get("loc", []) if x != "body")
        parts.append(f"{loc or '请求参数'}: {err.get('msg', '格式错误')}")
    message = "请求参数有误" + ("（" + "；".join(parts) + "）" if parts else "")
    return JSONResponse(status_code=400, content=fail(message, code=4001))


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404:
        return JSONResponse(status_code=404, content=fail("接口不存在", code=4001))
    if exc.status_code == 405:
        return JSONResponse(status_code=405, content=fail("请求方法不被允许", code=4001))
    return JSONResponse(status_code=exc.status_code, content=fail(str(exc.detail), code=4001))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content=fail("服务内部错误，请稍后重试或联系管理员", code=5000),
    )


app.include_router(meta.router, prefix=API_PREFIX)
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(psych.router, prefix=API_PREFIX)
app.include_router(risk.router, prefix=API_PREFIX)
app.include_router(academic.router, prefix=API_PREFIX)
app.include_router(progress.router, prefix=API_PREFIX)
app.include_router(life.router, prefix=API_PREFIX)
app.include_router(upsell.router, prefix=API_PREFIX)
app.include_router(chat.router, prefix=API_PREFIX)
app.include_router(ops.router, prefix=API_PREFIX)
app.include_router(ops.guardian_router, prefix=API_PREFIX)
app.include_router(workspace.router, prefix=API_PREFIX)
app.include_router(document_ai.router, prefix=API_PREFIX)
app.include_router(lifecycle.router, prefix=API_PREFIX)
app.include_router(fees.router, prefix=API_PREFIX)


@app.get("/health")
def health():
    return ok({"status": "ok", "service": settings.service_name, "api_prefix": API_PREFIX})


@app.get("/")
def root():
    return {
        "service": "qimei_service",
        "docs": "/docs",
        "health": "/health",
        "api_prefix": API_PREFIX,
        "note": "统一响应格式 {code, message, data}；code=0 表示成功。",
    }


@app.get(API_PREFIX + "/health")
def api_health():
    return ok({"status": "ok", "service": settings.service_name})


# --- 前端静态页面（frontend/qimei_web，纯静态、无构建步骤） ---
FRONTEND_DIR = REPO_ROOT / "frontend" / "qimei_web"


@app.get("/qimei")
def qimei_ui_redirect():
    return RedirectResponse("/qimei/")


if FRONTEND_DIR.is_dir():
    app.mount("/qimei", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="qimei-web")
