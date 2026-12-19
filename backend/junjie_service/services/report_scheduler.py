"""M5-06 报告调度：APScheduler BackgroundScheduler 的注册、重载与停机。"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from config import Settings, load_settings
from db import db_cursor
from schemas.report import REPORT_TYPES

logger = logging.getLogger("junjie.report.scheduler")

_lock = threading.RLock()
_scheduler: BackgroundScheduler | None = None
_scheduler_settings: Settings | None = None

_JOB_PREFIX = "junjie-report-schedule-"
_SUPPORTED_TYPES = frozenset({"daily_summary"})
_SCHEDULE_SELECT = (
    "SELECT id, report_type, schedule_cron, status, department_scope "
    "FROM report_schedule WHERE status = 1 AND config_kind = 'report'"
)


def _job_id(schedule_id: int) -> str:
    return f"{_JOB_PREFIX}{int(schedule_id)}"


def _zone(settings: Settings) -> ZoneInfo:
    return ZoneInfo(settings.report_timezone or "Asia/Shanghai")


def _run_scheduled_job(schedule_id: int) -> None:
    """APScheduler 工作线程入口；任何异常都在此收口，不能杀死调度器。"""
    settings = _scheduler_settings
    if settings is None:
        try:
            settings = load_settings()
        except Exception:  # noqa: BLE001
            logger.exception("scheduled job cannot load settings schedule_id=%s", schedule_id)
            return
    try:
        from services.report_workflow import execute_schedule

        execute_schedule(settings, int(schedule_id), actor=None)
        logger.info("scheduled report finished schedule_id=%s", schedule_id)
    except Exception as exc:  # noqa: BLE001 - persisted failed row + alert already handled
        logger.warning(
            "scheduled report failed schedule_id=%s error=%s: %s",
            schedule_id,
            type(exc).__name__,
            str(exc)[:300],
        )


def _refresh_jobs(settings: Settings) -> None:
    """从 report_schedule 重读启用的任务并同步到 APScheduler；调用方持锁。"""
    if not settings.report_scheduler_enabled:
        return
    scheduler = _scheduler
    if scheduler is None:
        return
    try:
        with db_cursor(settings) as cur:
            cur.execute(_SCHEDULE_SELECT)
            rows = cur.fetchall() or []
    except Exception:  # noqa: BLE001 - DB unavailable must not crash API process
        logger.exception("report scheduler reload skipped: failed to read report_schedule")
        return
    wanted: dict[str, tuple[dict[str, Any], CronTrigger]] = {}
    for row in rows:
        try:
            schedule_id = int(row["id"])
            report_type = str(row.get("report_type") or "")
            scope = row.get("department_scope")
            if report_type not in _SUPPORTED_TYPES or report_type not in REPORT_TYPES:
                logger.debug(
                    "skip schedule id=%s type=%s: report type not implemented",
                    schedule_id,
                    report_type,
                )
                continue
            if scope not in (None, ""):
                logger.debug(
                    "skip schedule id=%s scope=%s: only company-wide daily_summary is supported",
                    schedule_id,
                    scope,
                )
                continue
            cron = str(row.get("schedule_cron") or "").strip()
            trigger = CronTrigger.from_crontab(cron, timezone=_zone(settings))
            wanted[_job_id(schedule_id)] = (dict(row), trigger)
        except Exception as exc:  # noqa: BLE001 - one bad schedule must not block others
            logger.warning("skip invalid schedule row id=%s error=%s", row.get("id"), exc)
    for job in scheduler.get_jobs():
        if not job.id.startswith(_JOB_PREFIX):
            continue
        if job.id not in wanted:
            try:
                scheduler.remove_job(job.id)
            except Exception:  # noqa: BLE001
                logger.exception("failed removing obsolete report job id=%s", job.id)
    for job_id, (row, trigger) in wanted.items():
        schedule_id = int(row["id"])
        try:
            scheduler.add_job(
                _run_scheduled_job,
                trigger=trigger,
                id=job_id,
                name=f"report-schedule-{schedule_id}",
                args=[schedule_id],
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=300,
            )
        except Exception:  # noqa: BLE001
            logger.exception("failed registering report job id=%s", job_id)


def start_scheduler(settings: Settings | None = None) -> bool:
    """应用启动时调用；REPORT_SCHEDULER_ENABLED=false 时明确不启动。"""
    global _scheduler, _scheduler_settings
    settings = settings or load_settings()
    if not settings.report_scheduler_enabled:
        logger.info("report scheduler disabled by REPORT_SCHEDULER_ENABLED=false")
        return False
    with _lock:
        if _scheduler is not None and _scheduler.running:
            _scheduler_settings = settings
            _refresh_jobs(settings)
            return True
        scheduler = BackgroundScheduler(
            timezone=_zone(settings),
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
        )
        _scheduler = scheduler
        _scheduler_settings = settings
        _refresh_jobs(settings)
        try:
            scheduler.start()
        except Exception:  # noqa: BLE001
            logger.exception("failed starting report scheduler")
            _scheduler = None
            return False
        logger.info(
            "report scheduler started | timezone=%s jobs=%s",
            settings.report_timezone,
            len([j for j in scheduler.get_jobs() if j.id.startswith(_JOB_PREFIX)]),
        )
        return True


def reload_scheduler(settings: Settings | None = None) -> None:
    """调度 CRUD 提交后重新注册；未启动/已禁用时静默跳过。"""
    global _scheduler_settings
    settings = settings or _scheduler_settings or load_settings()
    with _lock:
        if not settings.report_scheduler_enabled:
            return
        if _scheduler is None or not _scheduler.running:
            return
        _scheduler_settings = settings
        _refresh_jobs(settings)


def shutdown_scheduler() -> None:
    global _scheduler
    with _lock:
        scheduler = _scheduler
        _scheduler = None
        if scheduler is not None and scheduler.running:
            try:
                scheduler.shutdown(wait=False)
            except Exception:  # noqa: BLE001
                logger.exception("failed stopping report scheduler")


def get_scheduler_status(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or _scheduler_settings or load_settings()
    with _lock:
        scheduler = _scheduler
        running = bool(scheduler is not None and scheduler.running)
        jobs: list[dict[str, Any]] = []
        if running and scheduler is not None:
            for job in scheduler.get_jobs():
                if not job.id.startswith(_JOB_PREFIX):
                    continue
                next_time: datetime | None = getattr(job, "next_run_time", None)
                jobs.append(
                    {
                        "id": job.id,
                        "schedule_id": int(job.id.removeprefix(_JOB_PREFIX)),
                        "name": job.name,
                        "next_run_time": next_time.isoformat() if next_time else None,
                    }
                )
        return {
            "enabled": bool(settings.report_scheduler_enabled),
            "running": running,
            "timezone": settings.report_timezone,
            "job_count": len(jobs),
            "jobs": jobs,
        }
