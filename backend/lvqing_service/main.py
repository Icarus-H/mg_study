"""lvqing_service 入口：模型接入/监控/知识库/客服对话/推荐/活动报名/转人工。

启动方式（任选其一）：
    cd backend/lvqing_service && uvicorn main:app --reload --port 8003
    python -m uvicorn backend.lvqing_service.main:app --reload --port 8003
"""
from __future__ import annotations

import logging
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

# 允许在 backend/lvqing_service 目录下用 `uvicorn main:app` 直接启动
if __package__ in (None, ""):
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    __package__ = "backend.lvqing_service"

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings, get_dify_settings
from .db import Database
from .deps import ok
from .errors import AppError
from .models import KnowledgeBase
from .routers import ALL_ROUTERS
from .services.chat_service import ChatService
from .services.config_seed import seed_intent_configs
from .services.customer_service_dify import CustomerServiceDify
from .services.event_service import EventService
from .services.external import ExternalClients
from .services.handoff_service import HandoffService
from .services.knowledge_service import KnowledgeService
from .services.llm_service import LlmService
from .services.monitor_service import Monitor

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("lvqing")


def _error_response(status_code: int, code: int, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "data": None},
    )


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or Settings.from_env()

    database = Database(settings)
    monitor = Monitor(settings)
    llm = LlmService(settings, monitor=monitor)
    knowledge = KnowledgeService(settings, llm_service=llm)
    customer_dify = None
    try:
        customer_dify = CustomerServiceDify(
            get_dify_settings("DIFY_M2_CHATFLOW_API_KEY")
        )
    except ValueError:
        logger.warning(
            "DIFY_M2_CHATFLOW_API_KEY is not configured; customer knowledge questions use local RAG"
        )
    external = ExternalClients(settings)
    event = EventService(settings, external)
    handoff = HandoffService(settings, external)
    chat = ChatService(
        settings,
        llm,
        knowledge,
        event,
        handoff,
        external,
        customer_dify=customer_dify,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        database.init()
        db = database.session()
        try:
            if settings.auto_seed:
                try:
                    llm.seed_default_models(db)
                    seed_intent_configs(db)
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    logger.warning("默认配置初始化失败（不影响启动）：%s", exc)
            if settings.auto_ingest:
                try:
                    # 仅在知识库为空时自动入库，避免每次启动重复切片
                    if db.query(KnowledgeBase).count() == 0:
                        result = knowledge.ingest(db)
                        logger.info(
                            "知识库自动入库：%s 篇 / %s 切片",
                            result.get("ingested_documents"),
                            result.get("ingested_chunks"),
                        )
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    logger.warning("知识库自动入库失败（可稍后调用 /knowledge/ingest）：%s", exc)
        finally:
            db.close()
        yield
        database.close()

    app = FastAPI(
        title="教育机构 AI 客服服务（lvqing）",
        version=settings.service_version,
        description="M0-06/M0-10/M2-01/03/04/05/06/09/10/11/13/14",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.monitor = monitor
    app.state.llm = llm
    app.state.knowledge = knowledge
    app.state.customer_dify = customer_dify
    app.state.external = external
    app.state.event = event
    app.state.handoff = handoff
    app.state.chat = chat

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def monitor_middleware(request: Request, call_next):
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            try:
                monitor.record_request(
                    request.method, request.url.path, status_code, elapsed_ms
                )
            except Exception:  # noqa: BLE001
                pass

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        return _error_response(exc.http_status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", []) if x not in ("body",))
        detail = first.get("msg", "参数校验失败")
        message = f"参数校验失败：{loc} {detail}".strip()
        return _error_response(400, 4001, message)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        status = exc.status_code
        code_map = {400: 4001, 401: 4010, 403: 4030, 404: 4040}
        message = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return _error_response(status, code_map.get(status, 5000), message)

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        logger.exception("未处理异常 %s %s", request.method, request.url.path)
        return _error_response(500, 5000, "服务内部错误")

    for router in ALL_ROUTERS:
        app.include_router(router)

    @app.get("/health", tags=["健康检查"])
    def health():
        return ok(
            {
                "service": settings.service_name,
                "version": settings.service_version,
            }
        )

    @app.get("/api/lvqing/health", tags=["健康检查"])
    def health_detail():
        db_status = "unknown"
        try:
            db = database.session()
            try:
                db.execute(text("SELECT 1"))
                db_status = "ok"
            finally:
                db.close()
        except Exception as exc:  # noqa: BLE001
            db_status = f"error: {exc}"[:120]
        return ok(
            {
                "service": settings.service_name,
                "version": settings.service_version,
                "database": db_status,
                "sqlite_fallback": database.fallback_used,
                "mock_base_services": settings.mock_base_services,
                "mock_llm": settings.mock_llm,
            }
        )

    # 官网客服前端（frontend/lvqing_web）同源托管在 /web/，访问根路径自动跳转
    web_dir = Path(__file__).resolve().parents[2] / "frontend" / "lvqing_web"
    if (web_dir / "index.html").is_file():
        app.mount("/web", StaticFiles(directory=str(web_dir), html=True), name="lvqing_web")

        @app.get("/", include_in_schema=False)
        def web_home():
            return RedirectResponse(url="/web/")

    return app


app = create_app()
