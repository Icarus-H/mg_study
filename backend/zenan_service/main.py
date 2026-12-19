"""zenan_service 入口：独立模型审计 + 写操作安全（FastAPI）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

_SERVICE_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SERVICE_DIR.parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.zenan_service.config import Settings  # noqa: E402
from backend.zenan_service.auth import get_current_actor  # noqa: E402
from backend.zenan_service.db import Database  # noqa: E402
from backend.zenan_service.errors import WriteOpsError  # noqa: E402
from backend.zenan_service.routers.batch import router as batch_router  # noqa: E402
from backend.zenan_service.routers.audit import router as audit_router  # noqa: E402
from backend.zenan_service.routers.compliance import router as compliance_router  # noqa: E402
from backend.zenan_service.routers.dedupe import router as dedupe_router  # noqa: E402
from backend.zenan_service.routers.leads import router as leads_router  # noqa: E402
from backend.zenan_service.routers.extraction import compat_router as extraction_compat_router, router as extraction_router  # noqa: E402
from backend.zenan_service.routers.profile import router as profile_router  # noqa: E402
from backend.zenan_service.routers.reviews import router as reviews_router  # noqa: E402
from backend.zenan_service.routers.recommendation import router as recommendation_router  # noqa: E402
from backend.zenan_service.routers.reports import router as reports_router  # noqa: E402
from backend.zenan_service.routers.sources import router as sources_router  # noqa: E402
from backend.zenan_service.routers.stats import router as stats_router  # noqa: E402
from backend.zenan_service.routers.write_ops import router as write_ops_router  # noqa: E402
from backend.zenan_service.services.audit_dify_client import MockAuditClient  # noqa: E402
from backend.zenan_service.services.audit_service import AuditService  # noqa: E402
from backend.zenan_service.services.junjie_audit_client import JunjieAuditClient  # noqa: E402
from backend.zenan_service.services.batch_service import BatchService  # noqa: E402
from backend.zenan_service.services.compliance_service import ComplianceService  # noqa: E402
from backend.zenan_service.services.extraction_service import ExtractionService  # noqa: E402
from backend.zenan_service.services.lead_service import LeadService  # noqa: E402
from backend.zenan_service.services.pii_mask import mask_output  # noqa: E402
from backend.zenan_service.services.profile_dimension_client import (  # noqa: E402
    DifyProfileDimensionClient,
    MockProfileDimensionClient,
)
from backend.zenan_service.services.profile_rule_service import ProfileRuleService  # noqa: E402
from backend.zenan_service.services.profile_evidence_service import ProfileEvidenceService  # noqa: E402
from backend.zenan_service.services.profile_review_service import ProfileReviewService  # noqa: E402
from backend.zenan_service.services.recommendation_service import RecommendationService  # noqa: E402
from backend.zenan_service.services.report_service import ReportService  # noqa: E402
from backend.zenan_service.services.source_service import SourceService  # noqa: E402
from backend.zenan_service.services.stats_service import StatsService  # noqa: E402
from backend.zenan_service.services.write_ops_service import WriteOpsService  # noqa: E402


def _short_errors(errors) -> str:
    parts = []
    for err in errors:
        loc = ".".join(str(item) for item in err.get("loc", ()) if item != "body")
        parts.append(f"{loc}: {err.get('msg', 'invalid')}" if loc else str(err.get("msg", "invalid")))
    return "; ".join(parts)[:300] or "请求体不合法"


def _headers_without_length(response) -> dict[str, str]:
    return {k: v for k, v in response.headers.items() if k.lower() != "content-length"}


def create_app(
    settings: Optional[Settings] = None,
    audit_service: Optional[AuditService] = None,
    write_ops_service: Optional[WriteOpsService] = None,
    source_service: Optional[SourceService] = None,
    extraction_service: Optional[ExtractionService] = None,
    profile_rule_service: Optional[ProfileRuleService] = None,
    profile_evidence_service: Optional[ProfileEvidenceService] = None,
    recommendation_service: Optional[RecommendationService] = None,
    profile_review_service: Optional[ProfileReviewService] = None,
    report_service: Optional[ReportService] = None,
    compliance_service: Optional[ComplianceService] = None,
    stats_service: Optional[StatsService] = None,
    batch_service: Optional[BatchService] = None,
    lead_service: Optional[LeadService] = None,
    profile_dimension_client=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="zenan_service", version=settings.service_version)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Session-Token"],
    )
    db = Database(settings)
    if audit_service is None:
        if settings.mock_base_services:
            audit_service = AuditService(
                settings, MockAuditClient(), audit_model=MockAuditClient.audit_model
            )
        else:
            audit_service = AuditService(
                settings, JunjieAuditClient(settings), audit_model=settings.audit_model_name
            )
    if write_ops_service is None:
        write_ops_service = WriteOpsService(settings, db, audit_service)
    if source_service is None:
        source_service = SourceService(settings, db)
    if extraction_service is None:
        extraction_service = ExtractionService(settings)
    if profile_rule_service is None:
        profile_rule_service = ProfileRuleService(db)
    if profile_evidence_service is None:
        profile_evidence_service = ProfileEvidenceService(db)
    if recommendation_service is None:
        recommendation_service = RecommendationService(
            db, profile_evidence_service, profile_rule_service
        )
    if profile_review_service is None:
        profile_review_service = ProfileReviewService(
            db, settings, evidence_service=profile_evidence_service
        )
    if report_service is None:
        report_service = ReportService(
            db,
            settings,
            evidence_service=profile_evidence_service,
            recommendation_service=recommendation_service,
        )
    if compliance_service is None:
        compliance_service = ComplianceService(db)
    if stats_service is None:
        stats_service = StatsService(db)
    if batch_service is None:
        batch_service = BatchService(
            settings,
            db,
            source_service,
            extraction_service,
            profile_evidence_service,
            report_service,
        )
    if lead_service is None:
        lead_service = LeadService(settings, db, extraction_service)
    if profile_dimension_client is None:
        if settings.mock_base_services:
            profile_dimension_client = MockProfileDimensionClient(settings)
        else:
            profile_dimension_client = DifyProfileDimensionClient(settings)
    app.state.settings = settings
    app.state.audit_service = audit_service
    app.state.db = db
    app.state.write_ops_service = write_ops_service
    app.state.source_service = source_service
    app.state.extraction_service = extraction_service
    app.state.profile_rule_service = profile_rule_service
    app.state.profile_evidence_service = profile_evidence_service
    app.state.recommendation_service = recommendation_service
    app.state.profile_review_service = profile_review_service
    app.state.report_service = report_service
    app.state.compliance_service = compliance_service
    app.state.stats_service = stats_service
    app.state.batch_service = batch_service
    app.state.lead_service = lead_service
    app.state.profile_dimension_client = profile_dimension_client
    # 所有业务路由统一校验俊钦 M0-05 登录态；/health 保持为无业务数据的探活接口。
    protected = [Depends(get_current_actor)]
    app.include_router(audit_router, dependencies=protected)
    app.include_router(write_ops_router, dependencies=protected)
    app.include_router(sources_router, dependencies=protected)
    app.include_router(extraction_router, dependencies=protected)
    app.include_router(extraction_compat_router, dependencies=protected)
    app.include_router(profile_router, dependencies=protected)
    app.include_router(recommendation_router, dependencies=protected)
    app.include_router(reviews_router, dependencies=protected)
    app.include_router(reports_router, dependencies=protected)
    app.include_router(dedupe_router, dependencies=protected)
    app.include_router(compliance_router, dependencies=protected)
    app.include_router(stats_router, dependencies=protected)
    app.include_router(batch_router, dependencies=protected)
    app.include_router(leads_router, dependencies=protected)

    # M1-08 输出统一脱敏：所有 JSON 响应默认将手机号/邮箱/证件号等替换为掩码。
    # 明文揭示接口 /api/zenan/compliance/reveal 豁免（它自己负责角色/目的/授权校验与留痕）。
    _MASK_EXEMPT_PATHS = {"/api/zenan/compliance/reveal"}

    @app.middleware("http")
    async def _pii_mask_middleware(request: Request, call_next):
        response = await call_next(request)
        if request.url.path in _MASK_EXEMPT_PATHS:
            return response
        content_type = response.headers.get("content-type", "")
        if "application/json" not in content_type:
            return response
        body = b""
        async for chunk in response.body_iterator:
            body += chunk
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return Response(
                content=body,
                status_code=response.status_code,
                headers=_headers_without_length(response),
                media_type=response.media_type,
            )
        extra_fields = [item.strip() for item in settings.pii_extra_fields.split(",") if item.strip()]
        masked = mask_output(parsed, extra_fields=extra_fields)
        content = json.dumps(masked, ensure_ascii=False).encode("utf-8")
        return Response(
            content=content,
            status_code=response.status_code,
            headers=_headers_without_length(response),
            media_type=response.media_type,
        )

    @app.get("/health")
    def health():
        return {
            "code": 0,
            "message": "ok",
            "data": {
                "status": "ok",
                "service": settings.service_name,
                "version": settings.service_version,
                "audit_mode": "mock" if settings.mock_base_services else "junjie",
                "audit_app": settings.audit_app_name,
                "auth_required": settings.auth_required,
                "write_ops": "enabled",
                "source_input": "enabled",
                "extraction": "enabled",
                "profile_rule_engine": "enabled",
                "profile_evidence": "enabled",
                "product_recommendation": "enabled",
                "profile_review": "enabled",
                "result_output": "enabled",
                "compliance": "enabled",
                "effect_stats": "enabled",
                "batch_jobs": "enabled",
                "leads": "enabled",
                "llm_extract_mode": "mock" if settings.mock_base_services else "dify",
            },
        }

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=400,
            content={"code": 4001, "message": f"参数校验失败: {_short_errors(exc.errors())}", "data": None},
        )

    @app.exception_handler(WriteOpsError)
    async def _write_ops_handler(request: Request, exc: WriteOpsError):
        return JSONResponse(status_code=exc.http_status, content=exc.to_body())

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception):
        return JSONResponse(
            status_code=500,
            content={"code": 5000, "message": "服务内部异常", "data": None},
        )

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = Settings.from_env()
    uvicorn.run(app, host="127.0.0.1", port=settings.port)
