"""M1-02 信息抽取路由：规则+LLM 双通道合并（extract）、规则批量（batch）、Excel 行（parse-excel）。"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.zenan_service.auth import bind_identity
from backend.zenan_service.errors import ValidationFailed
from backend.zenan_service.schemas.extraction import (
    BatchExtractEnvelope,
    BatchExtractRequest,
    ExtractEnvelope,
    ExtractExcelEnvelope,
    ExtractExcelRequest,
    ExtractRequest,
)
from backend.zenan_service.services.extractors import RuleBasedExtractor
from backend.zenan_service.services.parsers import ParseError, parse_text
from backend.zenan_service.services.profile_fields import FIELD_ORDER

router = APIRouter(prefix="/api/zenan/extraction", tags=["extraction"])

_rule_extractor = RuleBasedExtractor()


def _serialize_rule_hits(rule_hits) -> dict:
    out = {}
    for field, hits in rule_hits.items():
        first = hits[0]
        out[field] = {
            "field": field,
            "value": first.value,
            "raw_value": first.raw_value,
            "status": first.status,
            "confidence": round(first.confidence, 3),
            "sources": ["rule"],
            "method": first.method,
            "evidence": first.evidence,
            "candidates": [hit.candidate() for hit in hits],
            "needs_review": len(hits) > 1,
        }
    return out


@router.post("/extract", response_model=ExtractEnvelope)
def extract(payload: ExtractRequest, request: Request):
    """规则 + LLM 双通道抽取并合并。text 与 source_id 二选一；source_id 会读取已落库的文本/分段/record。"""
    service = request.app.state.extraction_service
    source_service = request.app.state.source_service
    source_id = payload.source_id
    record = None
    operator_id, _ = bind_identity(
        getattr(request.state, "actor", None), payload.operator_id, as_text=True
    )
    if source_id:
        _, text, segments, record = source_service.get_source_row_data(source_id)
    elif payload.text is not None and payload.text.strip():
        text = payload.text
        try:
            parsed = parse_text(text)
        except ParseError as exc:
            raise ValidationFailed(str(exc)) from exc
        segments = parsed.segments
    else:
        raise ValidationFailed("请提供 text 或 source_id")
    result = service.extract(text, segments=segments, record=record, operator_id=operator_id)
    result["source_id"] = source_id
    if source_id:
        # 对已落库 source 执行抽取时写回 parse_result.extraction
        source_service.save_extraction(source_id, result)
    return {"code": 0, "message": "ok", "data": result}


@router.post("/batch", response_model=BatchExtractEnvelope)
def batch_extract(payload: BatchExtractRequest, request: Request):
    """批量文本规则抽取，不调用 LLM（用于 Excel/批量导入的确定性字段索引）。"""
    results = []
    for text in payload.texts:
        raw_text = (text or "").strip()
        if not raw_text:
            results.append({"text": "", "fields": {}, "warnings": ["文本为空"], "needs_review": False})
            continue
        try:
            parsed = parse_text(raw_text)
        except ParseError as exc:
            results.append({"text": raw_text, "fields": {}, "warnings": [str(exc)], "needs_review": False})
            continue
        hits = _rule_extractor.extract(parsed.text, parsed.segments)
        fields = _serialize_rule_hits(hits)
        missing = [f for f in FIELD_ORDER if f not in fields]
        ambiguous = [f for f, obj in fields.items() if obj.get("needs_review")]
        results.append(
            {
                "text": raw_text,
                "fields": fields,
                "missing_fields": missing,
                "ambiguous_fields": ambiguous,
                "warnings": [],
                "needs_review": bool(ambiguous),
                "meta": {"mode": "rule_only"},
            }
        )
    return {"code": 0, "message": "ok", "data": {"total": len(results), "results": results}}


@router.post("/parse-excel", response_model=ExtractExcelEnvelope)
def parse_excel(payload: ExtractExcelRequest, request: Request):
    """对 Excel 导入产生的每条 source 做规则字段抽取（不调用 LLM）。"""
    source_service = request.app.state.source_service
    results = []
    for source_id in payload.source_ids:
        data, text, segments, record = source_service.get_source_row_data(source_id)
        hits = _rule_extractor.extract(text, segments, record)
        fields = _serialize_rule_hits(hits)
        missing = [f for f in FIELD_ORDER if f not in fields]
        ambiguous = [f for f, obj in fields.items() if obj.get("needs_review")]
        result = data.get("parse_result") or {}
        meta = result.get("meta") or {}
        results.append(
            {
                "source_id": data.get("id"),
                "row_number": meta.get("row_number"),
                "fields": fields,
                "missing_fields": missing,
                "ambiguous_fields": ambiguous,
                "warnings": [],
                "needs_review": bool(ambiguous),
                "meta": {"mode": "rule_only"},
            }
        )
    return {"code": 0, "message": "ok", "data": {"total": len(results), "results": results}}


# ---- 方案 v2 约定的兼容别名：/api/zenan/profile/extract 与 /api/zenan/sources/{id}/extract ----
compat_router = APIRouter(prefix="/api/zenan", tags=["extraction"])


@compat_router.post("/profile/extract", response_model=ExtractEnvelope)
def profile_extract(payload: ExtractRequest, request: Request):
    return extract(payload, request)


@compat_router.post("/sources/{source_id}/extract", response_model=ExtractEnvelope)
def extract_source(source_id: str, request: Request, operator_id: str | None = Query(None)):
    payload = ExtractRequest(source_id=source_id, operator_id=operator_id)
    return extract(payload, request)
