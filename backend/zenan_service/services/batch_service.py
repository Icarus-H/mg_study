"""M1-10 批量任务与失败处理。

- 大批量 Excel/PDF 等异步处理：建任务后由后台线程逐条执行，前端轮询进度。
- 单条失败隔离：每条独立 try/except + 独立事务，失败只记在该条，不影响整批。
- 重试：只重跑失败条目，attempts 留痕。
- 失败清单下载：导出失败条目的 Excel（输入摘要已脱敏）。

支持 job_type：
- extract_source：text / record / 文件（PDF、docx、txt、xlsx、csv）/ source_id → 入库并抽取；
- evaluate_subject：subject_type + subject_id → 证据推演并写快照；
- generate_report：生成单客户研判报告。
"""
from __future__ import annotations

import base64
import io
import json
import threading
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import func, select

from backend.zenan_service.config import Settings
from backend.zenan_service.db import Database
from backend.zenan_service.errors import ConflictError, NotFoundError, ValidationFailed
from backend.zenan_service.models import BatchJob, BatchJobItem
from backend.zenan_service.services.pii_mask import mask_text

JOB_TYPES = ("extract_source", "evaluate_subject", "generate_report")
TERMINAL_STATUSES = ("completed", "partial_success", "failed", "cancelled")
MAX_BATCH_ITEMS = 1000

_EXCEL_EXTS = {".xlsx", ".csv"}
_DOC_EXTS = {".pdf", ".docx", ".txt", ".md"}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return str(value)


def _now() -> datetime:
    return datetime.now()


class BatchService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        source_service: Any,
        extraction_service: Any,
        evidence_service: Any,
        report_service: Any,
    ):
        self.settings = settings
        self.db = db
        self.source_service = source_service
        self.extraction_service = extraction_service
        self.evidence_service = evidence_service
        self.report_service = report_service
        self._lock = threading.Lock()
        self._running: set[int] = set()

    # ------------------------------------------------------------------
    # 建任务
    # ------------------------------------------------------------------
    def create_job(
        self,
        job_type: str,
        items: list[dict[str, Any]],
        *,
        created_by: int | None = None,
        created_role: str | None = None,
        params: dict[str, Any] | None = None,
        run_async: bool = True,
    ) -> dict[str, Any]:
        if job_type not in JOB_TYPES:
            raise ValidationFailed(f"未知任务类型：{job_type}（支持 {'/'.join(JOB_TYPES)}）")
        if not isinstance(items, list) or not items:
            raise ValidationFailed("items 不能为空")
        if len(items) > MAX_BATCH_ITEMS:
            raise ValidationFailed(f"单批条目数超过上限（{MAX_BATCH_ITEMS} 条），请拆分为多个任务")
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValidationFailed(f"第 {idx + 1} 条 items 必须是对象")
        session = self.db.session()
        try:
            job = BatchJob(
                job_type=job_type,
                status="pending",
                total=len(items),
                processed=0,
                succeeded=0,
                failed=0,
                params_json=dict(params or {}),
                created_by=created_by,
                created_role=created_role,
            )
            session.add(job)
            session.flush()
            for idx, item in enumerate(items):
                session.add(
                    BatchJobItem(
                        job_id=job.id,
                        item_index=idx,
                        item_data_json=dict(item),
                        status="pending",
                        attempts=0,
                    )
                )
            session.commit()
            job_id = int(job.id)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        if run_async:
            self._start_async(job_id)
        else:
            self.process_job(job_id)
        return self.get_job(job_id)

    def create_extract_job_from_excel(
        self,
        content: bytes,
        filename: str | None,
        *,
        created_by: int | None = None,
        created_role: str | None = None,
        run_async: bool = True,
    ) -> dict[str, Any]:
        """把 Excel/CSV 的每一行作为一条抽取任务（大批量 Excel 异步处理）。"""
        from backend.zenan_service.services.parsers import ParseError, parse_spreadsheet, row_to_document

        if not content:
            raise ValidationFailed("表格文件内容为空")
        if len(content) > max(self.settings.max_upload_bytes, 1):
            raise ValidationFailed(
                f"文件超过大小上限（{self.settings.max_upload_bytes // (1024 * 1024)}MB）"
            )
        name = str(filename or "batch.xlsx")
        try:
            data = parse_spreadsheet(content, name)
        except ParseError as exc:
            raise ValidationFailed(str(exc)) from exc
        if not data.rows:
            raise ValidationFailed("表格没有可导入的数据行")
        items: list[dict[str, Any]] = []
        for row in data.rows:
            try:
                parsed = row_to_document(row)
                record = parsed.record or {}
            except ParseError:
                record = {}
            items.append(
                {
                    "record": record,
                    "row_number": row.row_number,
                    "file_name": PurePosixPath(name).name,
                }
            )
        return self.create_job(
            "extract_source",
            items,
            created_by=created_by,
            created_role=created_role,
            params={"file_name": PurePosixPath(name).name, "source": "excel"},
            run_async=run_async,
        )

    def create_extract_job_from_files(
        self,
        files: list[tuple[str, bytes]],
        *,
        created_by: int | None = None,
        created_role: str | None = None,
        run_async: bool = True,
    ) -> dict[str, Any]:
        """把多个 PDF/文档文件作为逐条抽取任务（大批量 PDF 异步处理）。"""
        if not files:
            raise ValidationFailed("未上传任何文件")
        if len(files) > MAX_BATCH_ITEMS:
            raise ValidationFailed(f"单批文件数超过上限（{MAX_BATCH_ITEMS} 个）")
        max_bytes = max(self.settings.max_upload_bytes, 1)
        items: list[dict[str, Any]] = []
        for name, content in files:
            safe_name = PurePosixPath(str(name or "file")).name
            ext = PurePosixPath(safe_name).suffix.lower()
            if ext not in _DOC_EXTS and ext not in _EXCEL_EXTS:
                raise ValidationFailed(f"不支持的批量文件格式: {safe_name}（{ext or '无扩展名'}）")
            if not content:
                raise ValidationFailed(f"文件内容为空: {safe_name}")
            if len(content) > max_bytes:
                raise ValidationFailed(
                    f"文件 {safe_name} 超过大小上限（{max_bytes // (1024 * 1024)}MB）"
                )
            items.append(
                {
                    "file_name": safe_name,
                    "file_base64": base64.b64encode(content).decode("ascii"),
                }
            )
        return self.create_job(
            "extract_source",
            items,
            created_by=created_by,
            created_role=created_role,
            params={"source": "files", "file_count": len(items)},
            run_async=run_async,
        )

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    def _start_async(self, job_id: int) -> None:
        thread = threading.Thread(
            target=self.process_job,
            args=(job_id,),
            name=f"zenan-batch-{job_id}",
            daemon=True,
        )
        thread.start()

    def process_job(self, job_id: int) -> dict[str, Any]:
        """执行任务（同步调用；API 默认放后台线程）。可安全重复调用。"""
        with self._lock:
            if job_id in self._running:
                return self.get_job(job_id)
            self._running.add(job_id)
        try:
            self._process(job_id)
        finally:
            with self._lock:
                self._running.discard(job_id)
        return self.get_job(job_id)

    def _process(self, job_id: int) -> None:
        session = self.db.session()
        try:
            job = session.get(BatchJob, int(job_id))
            if job is None:
                raise NotFoundError(f"批量任务不存在：{job_id}")
            if job.status == "cancelled":
                return
            job.status = "running"
            if job.started_at is None:
                job.started_at = _now()
            job.error_message = None
            session.commit()
            job_type = job.job_type
            operator_id = str(job.created_by) if job.created_by is not None else None
            item_ids = [
                int(row.id)
                for row in session.execute(
                    select(BatchJobItem)
                    .where(BatchJobItem.job_id == int(job_id))
                    .where(BatchJobItem.status == "pending")
                    .order_by(BatchJobItem.item_index.asc())
                )
                .scalars()
                .all()
            ]
        except Exception:
            session.rollback()
            self._mark_job_failed(job_id, "批量任务启动失败")
            raise
        finally:
            session.close()

        for item_id in item_ids:
            # 取消检查：每条开始前重读任务状态
            session = self.db.session()
            try:
                job = session.get(BatchJob, int(job_id))
                if job is None or job.status == "cancelled":
                    return
                item = session.get(BatchJobItem, item_id)
                if item is None or item.status != "pending":
                    continue
                item.started_at = _now()
                item.attempts = int(item.attempts or 0) + 1
                session.commit()
                data = dict(item.item_data_json or {})
            finally:
                session.close()

            error_message: str | None = None
            result: dict[str, Any] | None = None
            try:
                result = self._process_item(job_type, data, operator_id=operator_id, job_id=job_id)
            except Exception as exc:  # noqa: BLE001 — 单条失败隔离
                error_message = f"{type(exc).__name__}: {exc}"[:500]

            session = self.db.session()
            try:
                item = session.get(BatchJobItem, item_id)
                if item is None:
                    continue
                item.finished_at = _now()
                if error_message is None:
                    item.status = "success"
                    item.result_json = result
                    item.error_message = None
                else:
                    item.status = "failed"
                    item.result_json = None
                    item.error_message = error_message
                session.commit()
                self._recount(session, job_id)
                session.commit()
            except Exception:
                session.rollback()
            finally:
                session.close()

        # 汇总任务状态
        session = self.db.session()
        try:
            job = session.get(BatchJob, int(job_id))
            if job is None:
                return
            if job.status == "cancelled":
                return
            processed, succeeded, failed = self._counts(session, job_id)
            job.processed = processed
            job.succeeded = succeeded
            job.failed = failed
            if failed == 0:
                job.status = "completed"
            elif succeeded > 0:
                job.status = "partial_success"
            else:
                job.status = "failed"
                job.error_message = "所有条目处理失败，可查看失败清单或重试"
            job.finished_at = _now()
            session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()

    def _process_item(
        self,
        job_type: str,
        data: dict[str, Any],
        *,
        operator_id: str | None,
        job_id: int,
    ) -> dict[str, Any]:
        if job_type == "extract_source":
            return self._process_extract(data, operator_id=operator_id, job_id=job_id)
        if job_type == "evaluate_subject":
            subject_type = str(data.get("subject_type") or "formal")
            if subject_type not in ("formal", "potential"):
                raise ValidationFailed("subject_type 只能是 formal 或 potential")
            subject_id = data.get("subject_id")
            if subject_id is None:
                raise ValidationFailed("缺少 subject_id")
            try:
                subject_id = int(subject_id)
            except (TypeError, ValueError) as exc:
                raise ValidationFailed("subject_id 必须为数字") from exc
            evaluation = self.evidence_service.evaluate_subject(
                subject_type,
                subject_id,
                stage=data.get("stage"),
                product_lines=data.get("product_lines"),
                record_snapshot=True,
            )
            products = []
            for product in evaluation.get("products") or []:
                products.append(
                    {
                        "product_line": product.get("product_line"),
                        "rule_id": product.get("rule_id"),
                        "rule_name": product.get("rule_name"),
                        "eligibility": product.get("eligibility"),
                        "fit_score": product.get("fit_score"),
                        "tier": product.get("tier"),
                        "missing_fields": product.get("missing_fields"),
                    }
                )
            return {
                "subject_type": subject_type,
                "subject_id": subject_id,
                "product_count": len(products),
                "products": products,
            }
        if job_type == "generate_report":
            subject_type = str(data.get("subject_type") or "formal")
            if subject_type not in ("formal", "potential"):
                raise ValidationFailed("subject_type 只能是 formal 或 potential")
            if data.get("subject_id") is None:
                raise ValidationFailed("缺少 subject_id")
            try:
                subject_id = int(data["subject_id"])
            except (TypeError, ValueError) as exc:
                raise ValidationFailed("subject_id 必须为数字") from exc
            report = self.report_service.generate_report(
                subject_type=subject_type,
                subject_id=subject_id,
                product_line=data.get("product_line"),
                polish=bool(data.get("polish", True)),
                operator_id=int(operator_id) if operator_id and operator_id.isdigit() else None,
            )
            return {
                "report_id": report.get("report_id"),
                "subject_type": subject_type,
                "subject_id": subject_id,
                "product_line": report.get("product_line"),
                "llm_mode": report.get("llm_mode"),
            }
        raise ValidationFailed(f"未知任务类型：{job_type}")

    def _process_extract(
        self, data: dict[str, Any], *, operator_id: str | None, job_id: int
    ) -> dict[str, Any]:
        extra_meta = {"batch_job_id": job_id}
        if data.get("row_number") is not None:
            extra_meta["row_number"] = data.get("row_number")
        if data.get("source_id") is not None:
            source_id = str(data["source_id"])
            _, text, segments, record = self.source_service.get_source_row_data(source_id)
        elif isinstance(data.get("record"), dict) and data["record"]:
            created = self.source_service.ingest_import_row(
                dict(data["record"]), operator_id=operator_id, extra_meta=extra_meta
            )
            source_id = str(created["id"])
            _, text, segments, record = self.source_service.get_source_row_data(source_id)
        elif data.get("file_name") and data.get("file_base64"):
            name = PurePosixPath(str(data["file_name"])).name
            ext = PurePosixPath(name).suffix.lower()
            try:
                content = base64.b64decode(str(data["file_base64"]))
            except Exception as exc:  # noqa: BLE001
                raise ValidationFailed(f"文件内容解码失败: {name}") from exc
            if ext in _EXCEL_EXTS:
                created = self.source_service.ingest_spreadsheet(
                    content, name, operator_id=operator_id, extra_meta=extra_meta
                )
                return {
                    "source_type": "excel",
                    "total": created.get("total"),
                    "items": created.get("items"),
                    "extraction_saved": False,
                }
            created = self.source_service.ingest_document(
                content, name, operator_id=operator_id, extra_meta=extra_meta
            )
            source_id = str(created["id"])
            _, text, segments, record = self.source_service.get_source_row_data(source_id)
        elif data.get("text") is not None:
            created = self.source_service.ingest_text(
                str(data.get("text") or ""), operator_id=operator_id, extra_meta=extra_meta
            )
            source_id = str(created["id"])
            _, text, segments, record = self.source_service.get_source_row_data(source_id)
        else:
            raise ValidationFailed("条目缺少可处理的输入（text / record / 文件 / source_id）")

        extraction = self.extraction_service.extract(
            text, segments=segments, record=record, operator_id=operator_id
        )
        self.source_service.save_extraction(source_id, extraction)
        meta = extraction.get("meta") if isinstance(extraction.get("meta"), dict) else {}
        return {
            "source_id": source_id,
            "fields": extraction.get("fields", {}),
            "llm_status": meta.get("llm_status"),
            "missing_fields": extraction.get("missing_fields", []),
            "extraction_saved": True,
        }

    # ------------------------------------------------------------------
    # 重试 / 取消
    # ------------------------------------------------------------------
    def retry_job(
        self,
        job_id: int,
        *,
        item_ids: list[int] | None = None,
        run_async: bool = True,
    ) -> dict[str, Any]:
        session = self.db.session()
        try:
            job = session.get(BatchJob, int(job_id))
            if job is None:
                raise NotFoundError(f"批量任务不存在：{job_id}")
            if job.status == "running":
                raise ConflictError("任务正在运行，无法重试")
            query = (
                select(BatchJobItem)
                .where(BatchJobItem.job_id == int(job_id))
                .where(BatchJobItem.status == "failed")
            )
            if item_ids:
                wanted = {int(i) for i in item_ids}
                query = query.where(BatchJobItem.id.in_(wanted))
            failed_items = list(session.execute(query).scalars().all())
            if not failed_items:
                raise ValidationFailed("没有可重试的失败条目")
            for item in failed_items:
                item.status = "pending"
                item.error_message = None
                item.result_json = None
                item.finished_at = None
            job.status = "pending"
            job.error_message = None
            job.started_at = None
            job.finished_at = None
            session.flush()
            processed, succeeded, failed = self._counts(session, job_id)
            job.processed = processed
            job.succeeded = succeeded
            job.failed = failed
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        if run_async:
            self._start_async(job_id)
        else:
            self.process_job(job_id)
        return self.get_job(job_id)

    def cancel_job(self, job_id: int) -> dict[str, Any]:
        session = self.db.session()
        try:
            job = session.get(BatchJob, int(job_id))
            if job is None:
                raise NotFoundError(f"批量任务不存在：{job_id}")
            if job.status in TERMINAL_STATUSES:
                raise ValidationFailed("任务已结束，无法取消")
            job.status = "cancelled"
            job.error_message = "用户已取消"
            job.finished_at = _now()
            session.flush()
            processed, succeeded, failed = self._counts(session, job_id)
            job.processed = processed
            job.succeeded = succeeded
            job.failed = failed
            session.commit()
            return self._job_view(job)
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    # ------------------------------------------------------------------
    # 查询 / 失败清单
    # ------------------------------------------------------------------
    @staticmethod
    def _counts(session, job_id: int) -> tuple[int, int, int]:
        rows = session.execute(
            select(BatchJobItem.status, func.count())
            .where(BatchJobItem.job_id == int(job_id))
            .group_by(BatchJobItem.status)
        ).all()
        by_status = {str(status): int(count) for status, count in rows}
        succeeded = by_status.get("success", 0)
        failed = by_status.get("failed", 0)
        pending = by_status.get("pending", 0)
        total = sum(by_status.values())
        processed = total - pending
        return processed, succeeded, failed

    def _recount(self, session, job_id: int) -> None:
        job = session.get(BatchJob, int(job_id))
        if job is None:
            return
        processed, succeeded, failed = self._counts(session, job_id)
        job.processed = processed
        job.succeeded = succeeded
        job.failed = failed

    @staticmethod
    def _job_view(job: BatchJob) -> dict[str, Any]:
        total = int(job.total or 0)
        processed = int(job.processed or 0)
        return {
            "job_id": int(job.id),
            "job_type": job.job_type,
            "status": job.status,
            "total": total,
            "processed": processed,
            "succeeded": int(job.succeeded or 0),
            "failed": int(job.failed or 0),
            "pending": max(total - processed, 0),
            "progress_percent": round(processed * 100.0 / total, 2) if total else 0.0,
            "params": job.params_json,
            "created_by": job.created_by,
            "created_role": job.created_role,
            "error_message": job.error_message,
            "started_at": _iso(job.started_at),
            "finished_at": _iso(job.finished_at),
            "create_time": _iso(job.create_time),
            "update_time": _iso(job.update_time),
        }

    @staticmethod
    def _item_view(item: BatchJobItem) -> dict[str, Any]:
        return {
            "item_id": int(item.id),
            "item_index": int(item.item_index or 0),
            "status": item.status,
            "attempts": int(item.attempts or 0),
            "result": item.result_json,
            "error_message": item.error_message,
            "started_at": _iso(item.started_at),
            "finished_at": _iso(item.finished_at),
        }

    @staticmethod
    def _input_summary(data: dict[str, Any]) -> str:
        if data.get("source_id") is not None:
            summary = f"来源 #{data.get('source_id')}"
        elif data.get("file_name"):
            summary = f"文件 {data.get('file_name')}"
        elif data.get("record"):
            summary = f"记录 {json.dumps(data.get('record'), ensure_ascii=False)}"
        elif data.get("subject_id") is not None:
            summary = f"{data.get('subject_type', 'formal')} #{data.get('subject_id')}"
            if data.get("product_line"):
                summary += f"（{data.get('product_line')}）"
        elif data.get("text") is not None:
            summary = str(data.get("text"))
        else:
            summary = json.dumps(data, ensure_ascii=False)
        return mask_text(summary[:300])

    def get_job(self, job_id: int, *, include_items: bool = True) -> dict[str, Any]:
        session = self.db.session()
        try:
            job = session.get(BatchJob, int(job_id))
            if job is None:
                raise NotFoundError(f"批量任务不存在：{job_id}")
            data = self._job_view(job)
            if include_items:
                items = (
                    session.execute(
                        select(BatchJobItem)
                        .where(BatchJobItem.job_id == int(job_id))
                        .order_by(BatchJobItem.item_index.asc(), BatchJobItem.id.asc())
                    )
                    .scalars()
                    .all()
                )
                data["items"] = [self._item_view(item) for item in items]
            return data
        finally:
            session.close()

    def list_jobs(
        self,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        session = self.db.session()
        try:
            stmt = select(BatchJob)
            if status:
                stmt = stmt.where(BatchJob.status == status)
            if job_type:
                stmt = stmt.where(BatchJob.job_type == job_type)
            total = int(
                session.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0
            )
            rows = (
                session.execute(
                    stmt.order_by(BatchJob.id.desc()).offset(offset).limit(limit)
                )
                .scalars()
                .all()
            )
            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "items": [self._job_view(row) for row in rows],
            }
        finally:
            session.close()

    def failed_items(self, job_id: int) -> dict[str, Any]:
        session = self.db.session()
        try:
            job = session.get(BatchJob, int(job_id))
            if job is None:
                raise NotFoundError(f"批量任务不存在：{job_id}")
            rows = (
                session.execute(
                    select(BatchJobItem)
                    .where(BatchJobItem.job_id == int(job_id))
                    .where(BatchJobItem.status == "failed")
                    .order_by(BatchJobItem.item_index.asc())
                )
                .scalars()
                .all()
            )
            items = []
            for row in rows:
                data = dict(row.item_data_json or {})
                view = self._item_view(row)
                view["item_index"] = int(row.item_index or 0) + 1
                view["input_summary"] = self._input_summary(data)
                items.append(view)
            return {"job_id": int(job_id), "total": len(items), "items": items}
        finally:
            session.close()

    def export_failed_excel(self, job_id: int) -> tuple[bytes, str, int]:
        data = self.failed_items(job_id)
        items = data["items"]
        if not items:
            raise ValidationFailed("该任务没有失败条目")
        wb = Workbook()
        ws = wb.active
        ws.title = "失败清单"
        headers = ["序号", "条目", "错误原因", "尝试次数", "完成时间"]
        ws.append(headers)
        header_fill = PatternFill("solid", fgColor="1F4E79")
        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for item in items:
            ws.append(
                [
                    item.get("item_index"),
                    item.get("input_summary"),
                    item.get("error_message"),
                    item.get("attempts"),
                    item.get("finished_at"),
                ]
            )
        widths = [8, 40, 60, 10, 20]
        for idx, width in enumerate(widths, start=1):
            ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = width
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), f"batch_{int(job_id)}_failures.xlsx", len(items)

    def _mark_job_failed(self, job_id: int, message: str) -> None:
        session = self.db.session()
        try:
            job = session.get(BatchJob, int(job_id))
            if job is not None and job.status not in TERMINAL_STATUSES:
                job.status = "failed"
                job.error_message = message
                job.finished_at = _now()
                session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()
