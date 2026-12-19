"""M1-01 输入服务：文本 / 语音 / PDF·DOCX·TXT·MD 文档 / Excel·CSV / 导入 record 统一解析并落库到 customer_source。"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from backend.zenan_service.config import Settings
from backend.zenan_service.db import Database
from backend.zenan_service.errors import NotFoundError, ValidationFailed, WriteOpsError
from backend.zenan_service.models import CustomerSource
from backend.zenan_service.services.asr_client import AsrError, DifyAsrClient
from backend.zenan_service.services.extractors import FieldHit, RuleBasedExtractor
from backend.zenan_service.services.parsers import (
    AUDIO_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    ParseError,
    ParsedDocument,
    Segment,
    parse_document,
    parse_spreadsheet,
    parse_text,
    row_to_document,
)

logger = logging.getLogger("zenan.sources")

MAX_SPREADSHEET_ROWS = 1000


def _safe_filename(filename: str | None) -> str:
    name = (filename or "").strip()
    if "\\" in name:
        name = PureWindowsPath(name).name
    if "/" in name:
        name = PurePosixPath(name).name
    return name or "upload"


def _serialize_source(row: CustomerSource) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "source_type": row.source_type,
        "file_name": row.file_name,
        "parse_status": row.parse_status,
        "parse_result": row.parse_result,
        "parse_error": row.parse_error,
        "operator_id": str(row.operator_id) if row.operator_id is not None else "",
        "create_time": row.create_time,
    }


def _parse_operator_id(operator_id: str | None) -> int | None:
    if operator_id is None or str(operator_id).strip() == "":
        return None
    try:
        return int(str(operator_id).strip())
    except (TypeError, ValueError) as exc:
        raise ValidationFailed("operator_id 必须为数字") from exc


def _serialize_rule_fields(rule_hits: dict[str, list[FieldHit]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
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
        }
    return out


def build_parse_result(
    parsed: ParsedDocument,
    rule_fields: dict[str, Any],
    *,
    extra_meta: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    meta = dict(parsed.meta or {})
    if extra_meta:
        meta.update(extra_meta)
    result: dict[str, Any] = {
        "text": parsed.text,
        "meta": meta,
        "segments": parsed.segments_as_dicts(),
        "fields_rule": rule_fields,
        "warnings": list(warnings or []),
    }
    if parsed.record is not None:
        result["record"] = parsed.record
    return result


class SourceService:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        extractor: RuleBasedExtractor | None = None,
        asr_client: Any = None,
    ):
        self.settings = settings
        self.db = database
        self.extractor = extractor or RuleBasedExtractor()
        self.asr_client = asr_client

    # ---------- 内部工具 ----------
    def _rule_fields(
        self,
        text: str,
        segments: list[Segment],
        record: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return _serialize_rule_fields(self.extractor.extract(text, segments, record))

    @staticmethod
    def _extract_record(row: CustomerSource) -> dict[str, Any] | None:
        result = row.parse_result or {}
        rec = result.get("record")
        return rec if isinstance(rec, dict) else None

    @staticmethod
    def _extract_segments(row: CustomerSource) -> list[Segment]:
        result = row.parse_result or {}
        raw = result.get("segments") or []
        return [Segment.from_dict(s) for s in raw if isinstance(s, dict)]

    def _cleanup_failed_row(self, row: CustomerSource) -> int | None:
        """提交失败记录并返回主键（用于错误响应里附带 source_id）。"""
        try:
            with self.db.session() as session:
                session.add(row)
                session.commit()
                session.refresh(row)
                return row.id
        except Exception:  # noqa: BLE001
            logger.exception("保存失败输入记录时出错")
            return None

    def _save_pending_row(self, row: CustomerSource) -> int:
        with self.db.session() as session:
            session.add(row)
            session.commit()
            session.refresh(row)
            return row.id

    # ---------- 文本 ----------
    def ingest_text(
        self,
        content: str,
        *,
        source_type: str = "text",
        operator_id: str | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        text = (content or "").strip()
        if not text:
            raise ValidationFailed("文本内容不能为空")
        op_id = _parse_operator_id(operator_id)
        parsed = parse_text(text)
        rule_fields = self._rule_fields(parsed.text, parsed.segments)
        parse_result = build_parse_result(parsed, rule_fields, extra_meta=extra_meta)
        row = CustomerSource(
            source_type=source_type or "text",
            raw_content=parsed.text,
            file_name=None,
            parse_status="success",
            parse_result=parse_result,
            parse_error=None,
            operator_id=op_id,
        )
        with self.db.session() as session:
            session.add(row)
            session.commit()
            session.refresh(row)
            return _serialize_source(row)

    # ---------- 语音 ----------
    def ingest_voice(
        self,
        content: bytes,
        filename: str | None,
        *,
        operator_id: str | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not content:
            raise ValidationFailed("音频文件为空")
        if len(content) > max(self.settings.max_audio_bytes, 1):
            raise ValidationFailed(f"音频文件超过大小上限（{self.settings.max_audio_bytes // (1024 * 1024)}MB）")
        name = _safe_filename(filename)
        ext = PurePosixPath(name).suffix.lower()
        if ext not in AUDIO_EXTENSIONS:
            raise ValidationFailed(f"不支持的音频格式: {ext or '无扩展名'}")
        op_id = _parse_operator_id(operator_id)

        client = self.asr_client
        if client is None:
            if self.settings.mock_base_services:
                message = "当前为 MOCK 模式，未启用 Dify 语音转文字（/audio-to-text），请配置 DIFY_API_KEY_ZENAN_ASR 或注入 asr_client"
                row = CustomerSource(
                    source_type="text",
                    raw_content=None,
                    file_name=name,
                    parse_status="failed",
                    parse_result={"meta": {"input_mode": "voice", "file_name": name}},
                    parse_error=message,
                    operator_id=op_id,
                )
                source_id = self._cleanup_failed_row(row)
                raise WriteOpsError(
                    message,
                    code=5000,
                    http_status=503,
                    data={"source_id": source_id},
                )
            if not self.settings.asr_api_key or not self.settings.dify_base_url_normalized:
                message = "语音转写未配置：请在 .env 设置 DIFY_BASE_URL 与 DIFY_API_KEY_ZENAN_ASR（Dify 工作空间需配置默认语音转文字模型）"
                row = CustomerSource(
                    source_type="text",
                    raw_content=None,
                    file_name=name,
                    parse_status="failed",
                    parse_result={"meta": {"input_mode": "voice", "file_name": name}},
                    parse_error=message,
                    operator_id=op_id,
                )
                source_id = self._cleanup_failed_row(row)
                raise WriteOpsError(
                    message,
                    code=5000,
                    http_status=503,
                    data={"source_id": source_id},
                )
            client = DifyAsrClient(self.settings)
        try:
            asr = client.transcribe(content, name, operator_id=str(operator_id) if operator_id else None)
        except AsrError as exc:
            row = CustomerSource(
                source_type="text",
                raw_content=None,
                file_name=name,
                parse_status="failed",
                parse_result={"meta": {"input_mode": "voice", "file_name": name}},
                parse_error=exc.message,
                operator_id=op_id,
            )
            source_id = self._cleanup_failed_row(row)
            raise WriteOpsError(exc.message, code=5000, http_status=exc.http_status, data={"source_id": source_id}) from exc

        transcript = (asr.transcript or "").strip()
        if not transcript:
            row = CustomerSource(
                source_type="text",
                raw_content=None,
                file_name=name,
                parse_status="failed",
                parse_result={"meta": {"input_mode": "voice", "file_name": name}},
                parse_error="语音转写结果为空",
                operator_id=op_id,
            )
            source_id = self._cleanup_failed_row(row)
            raise ValidationFailed("语音转写结果为空", data={"source_id": source_id})

        parsed = parse_text(transcript)
        rule_fields = self._rule_fields(parsed.text, parsed.segments)
        meta = {
            "input_mode": "voice",
            "file_name": name,
            "transcript": transcript,
            "asr": {"model": asr.model, "language": asr.language, "latency_ms": asr.latency_ms},
        }
        if extra_meta:
            meta.update(extra_meta)
        parse_result = build_parse_result(parsed, rule_fields, extra_meta=meta)
        row = CustomerSource(
            source_type="text",
            raw_content=transcript,
            file_name=name,
            parse_status="success",
            parse_result=parse_result,
            parse_error=None,
            operator_id=op_id,
        )
        with self.db.session() as session:
            session.add(row)
            session.commit()
            session.refresh(row)
            data = _serialize_source(row)
        data["transcript"] = transcript
        data["language"] = asr.language
        data["asr_model"] = asr.model
        return data

    # ---------- 文档（txt/md/docx/pdf） ----------
    def ingest_document(
        self,
        content: bytes,
        filename: str | None,
        *,
        operator_id: str | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not content:
            raise ValidationFailed("文件内容为空")
        if len(content) > max(self.settings.max_upload_bytes, 1):
            raise ValidationFailed(f"文件超过大小上限（{self.settings.max_upload_bytes // (1024 * 1024)}MB）")
        name = _safe_filename(filename)
        ext = PurePosixPath(name).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS and ext not in {".xlsx", ".csv"}:
            raise ValidationFailed(f"不支持的文档格式: {ext or '无扩展名'}")
        op_id = _parse_operator_id(operator_id)
        source_type = "pdf_resume" if ext == ".pdf" else "manual" if ext == ".docx" else "text"
        try:
            parsed = parse_document(content, name)
            rule_fields = self._rule_fields(parsed.text, parsed.segments, parsed.record)
            meta = {"file_name": name, "file_format": ext.lstrip(".")}
            if extra_meta:
                meta.update(extra_meta)
            parse_result = build_parse_result(parsed, rule_fields, extra_meta=meta)
        except ParseError as exc:
            row = CustomerSource(
                source_type=source_type,
                raw_content=None,
                file_name=name,
                parse_status="failed",
                parse_result={"meta": {"file_name": name, "file_format": ext.lstrip(".")}},
                parse_error=str(exc),
                operator_id=op_id,
            )
            source_id = self._cleanup_failed_row(row)
            raise ValidationFailed(str(exc), data={"source_id": source_id}) from exc

        row = CustomerSource(
            source_type=source_type,
            raw_content=parsed.text,
            file_name=name,
            parse_status="success",
            parse_result=parse_result,
            parse_error=None,
            operator_id=op_id,
        )
        with self.db.session() as session:
            session.add(row)
            session.commit()
            session.refresh(row)
            return _serialize_source(row)

    # ---------- 表格（excel / csv） ----------
    def ingest_spreadsheet(
        self,
        content: bytes,
        filename: str | None,
        *,
        operator_id: str | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not content:
            raise ValidationFailed("表格文件内容为空")
        if len(content) > max(self.settings.max_upload_bytes, 1):
            raise ValidationFailed(f"文件超过大小上限（{self.settings.max_upload_bytes // (1024 * 1024)}MB）")
        name = _safe_filename(filename)
        op_id = _parse_operator_id(operator_id)
        try:
            data = parse_spreadsheet(content, name)
        except ParseError as exc:
            raise ValidationFailed(str(exc)) from exc
        if len(data.rows) > MAX_SPREADSHEET_ROWS:
            raise ValidationFailed(f"表格行数超过上限（{MAX_SPREADSHEET_ROWS} 行），请拆分后分批导入")

        items: list[dict[str, Any]] = []
        rows_to_save: list[CustomerSource] = []
        for row in data.rows:
            try:
                parsed = row_to_document(row)
            except ParseError:
                continue
            rule_fields = self._rule_fields(parsed.text, parsed.segments, parsed.record)
            meta = {
                "input_mode": "excel",
                "file_name": name,
                "file_format": data.meta.get("format"),
                "row_number": row.row_number,
                "headers": data.headers,
            }
            if extra_meta:
                meta.update(extra_meta)
            parse_result = build_parse_result(parsed, rule_fields, extra_meta=meta)
            row_obj = CustomerSource(
                source_type="excel",
                raw_content=parsed.text,
                file_name=name,
                parse_status="success",
                parse_result=parse_result,
                parse_error=None,
                operator_id=op_id,
            )
            rows_to_save.append(row_obj)
        if not rows_to_save:
            raise ValidationFailed("表格没有可导入的数据行")

        with self.db.session() as session:
            session.add_all(rows_to_save)
            session.commit()
            for row_obj, src_row in zip(rows_to_save, data.rows):
                session.refresh(row_obj)
                result = row_obj.parse_result or {}
                items.append(
                    {
                        "row_number": src_row.row_number,
                        "source_id": str(row_obj.id),
                        "parse_status": row_obj.parse_status,
                        "fields": result.get("fields_rule", {}),
                        "parse_error": None,
                    }
                )
        return {"source_type": "excel", "total": len(items), "items": items}

    # ---------- 导入 record ----------
    def ingest_import_row(
        self,
        record: dict[str, Any],
        *,
        operator_id: str | None = None,
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(record, dict) or not any(str(v).strip() for v in record.values() if v is not None):
            raise ValidationFailed("record 不能为空")
        op_id = _parse_operator_id(operator_id)
        segments: list[Segment] = []
        lines: list[str] = []
        for col, val in record.items():
            if val is None or not str(val).strip():
                continue
            line = f"{col}：{val}"
            segments.append(Segment(index=len(segments), text=line, col=str(col)))
            lines.append(line)
        text = "\n".join(lines)
        meta = {"format": "record", "input_mode": "import", "headers": list(record.keys())}
        if extra_meta:
            meta.update(extra_meta)
        parsed = ParsedDocument(
            text=text,
            segments=segments,
            meta=meta,
            record={str(k): v for k, v in record.items() if v is not None and str(v).strip()},
        )
        rule_fields = self._rule_fields(parsed.text, parsed.segments, parsed.record)
        parse_result = build_parse_result(parsed, rule_fields)
        row = CustomerSource(
            source_type="import",
            raw_content=text,
            file_name=None,
            parse_status="success",
            parse_result=parse_result,
            parse_error=None,
            operator_id=op_id,
        )
        with self.db.session() as session:
            session.add(row)
            session.commit()
            session.refresh(row)
            return _serialize_source(row)

    # ---------- 查询 ----------
    def list_sources(self, *, operator_id: str | None = None, limit: int = 50) -> dict[str, Any]:
        op_id = _parse_operator_id(operator_id)
        with self.db.session() as session:
            query = session.query(CustomerSource)
            if op_id is not None:
                query = query.filter(CustomerSource.operator_id == op_id)
            total = query.count()
            rows = query.order_by(CustomerSource.id.desc()).limit(max(1, min(int(limit), 500))).all()
            items = [_serialize_source(r) for r in rows]
        return {"total": total, "items": items}

    def save_extraction(self, source_id: str, extraction: dict[str, Any]) -> dict[str, Any]:
        """把抽取结果写回 customer_source.parse_result['extraction']（只改 zenan 自有表）。"""
        try:
            sid = int(str(source_id))
        except (TypeError, ValueError) as exc:
            raise ValidationFailed("source_id 必须为数字") from exc
        with self.db.session() as session:
            row = session.get(CustomerSource, sid)
            if row is None:
                raise NotFoundError("来源记录不存在")
            result = dict(row.parse_result or {})
            result["extraction"] = extraction
            row.parse_result = result
            # M1-03 二期 2A：抽取落库同事务自动追加证据并回写画像缓存（不弹确认、不调审计）
            from backend.zenan_service.services.profile_evidence_service import (
                append_evidence_from_source,
            )

            evidence_sync = append_evidence_from_source(
                session, row, extraction, operator_id=row.operator_id
            )
            result = dict(row.parse_result or {})
            result["evidence_sync"] = evidence_sync
            row.parse_result = result
            session.commit()
            session.refresh(row)
            return _serialize_source(row)

    def get_source(self, source_id: str) -> dict[str, Any]:
        try:
            sid = int(str(source_id))
        except (TypeError, ValueError) as exc:
            raise ValidationFailed("source_id 必须为数字") from exc
        with self.db.session() as session:
            row = session.get(CustomerSource, sid)
            if row is None:
                raise NotFoundError("来源记录不存在")
            return _serialize_source(row)

    def get_source_row_data(self, source_id: str) -> tuple[dict[str, Any], str, list[Segment], dict[str, Any] | None]:
        try:
            sid = int(str(source_id))
        except (TypeError, ValueError) as exc:
            raise ValidationFailed("source_id 必须为数字") from exc
        with self.db.session() as session:
            row = session.get(CustomerSource, sid)
            if row is None:
                raise NotFoundError("来源记录不存在")
            data = _serialize_source(row)
            raw = row.parse_result or {}
            text = str(raw.get("text") or row.raw_content or "")
            segments = self._extract_segments(row)
            record = self._extract_record(row)
            return data, text, segments, record
