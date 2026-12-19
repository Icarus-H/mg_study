"""后台定时任务：每日问候、上课打卡提醒、自定义提醒/考试节点扫描、7 天沉默召回。"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from clients import notify_send
from config import settings
from models import StudentChatMessage, StudentInfo, StudentPsychProfile
from services import academic_service, memory_service, notification_service, progress_service, psych_service, workspace_service
from utils import now, today

logger = logging.getLogger("qimei.scheduler")

_scheduler = None
_stop_event = None
_thread = None


def _hhmm(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def run_morning_greeting(db: Session, *, current: datetime | None = None) -> dict:
    """工作日 07:00 每日问候：问候 + 网络热梗 + 目标国家宣传视频（每学生每天最多一次）。"""
    current = current or now()
    if current.isoweekday() not in settings.workdays:
        return {"skipped": "not_workday"}
    if _hhmm(current) != settings.morning_greeting_time:
        return {"skipped": "not_time"}
    day = current.date()

    students = db.scalars(
        select(StudentInfo).where(StudentInfo.status == "active").order_by(StudentInfo.id)
    ).all()
    sent = 0
    for student in students:
        profile = psych_service.get_or_create_profile(db, student.id)
        from services.care_preferences import allowed
        if not allowed(db,student.id,current,profile.last_morning_greeting_date):
            continue
        if profile.last_morning_greeting_date == day:
            continue
        text = psych_service.build_care_push(
            db,
            student.abroad_country,
            greeting_text="早上好呀～新的一天也要元气满满，记得吃早餐，路上注意安全。",
            include_video=True,
        )
        res = notify_send(
            db,
            user_id=student.user_id,
            notification_type="morning_greeting",
            title="早安，今天也要元气满满",
            content=text,
            target_url="/qimei/?view=chat",
            channels=["system"],
            related_type="student",
            related_id=student.id,
        )
        if res.get("send_status") == "sent":
            profile.last_morning_greeting_date = day
            db.add(profile)
            sent += 1
    if students:
        db.commit()  # 即使全部失败也要保留出站回执。
    return {"scanned": len(students), "sent": sent}


def run_class_reminder(db: Session, *, current: datetime | None = None) -> dict:
    """工作日 07:50 提醒 08:00 上课打卡，防止迟到（每学生每天最多一次）。"""
    current = current or now()
    if current.isoweekday() not in settings.workdays:
        return {"skipped": "not_workday"}
    if _hhmm(current) != settings.class_reminder_time:
        return {"skipped": "not_time"}
    day = current.date()

    students = db.scalars(
        select(StudentInfo).where(StudentInfo.status == "active").order_by(StudentInfo.id)
    ).all()
    sent = 0
    for student in students:
        profile = psych_service.get_or_create_profile(db, student.id)
        from services.care_preferences import allowed
        if not allowed(db,student.id,current,profile.last_class_reminder_date):
            continue
        if profile.last_class_reminder_date == day:
            continue
        res = notify_send(
            db,
            user_id=student.user_id,
            notification_type="class_reminder",
            title=f"还有 10 分钟上课，记得打卡～（{settings.class_start_time}）",
            content=(
                f"今天 {settings.class_start_time} 有课，还有 10 分钟。"
                "请准时进入课堂并完成打卡，别迟到啦～如果你今天请假或有其他安排，记得联系班主任。"
            ),
            target_url="/qimei/?view=chat",
            channels=["system"],
            related_type="student",
            related_id=student.id,
        )
        if res.get("send_status") == "sent":
            profile.last_class_reminder_date = day
            db.add(profile)
            sent += 1
    if students:
        db.commit()  # 即使全部失败也要保留出站回执。
    return {"scanned": len(students), "sent": sent}


def run_scheduler_tick(db: Session, *, current: datetime | None = None) -> dict:
    """一次调度扫描：自定义提醒 / 考试节点 / 每日问候 / 打卡提醒 / 7天沉默召回。"""
    current = current or now()
    result: dict = {"at": current.isoformat(sep=" ")}
    steps = [
        ("custom_reminders", lambda: academic_service.scan_custom_reminders(db, current=current)),
        ("deadline_reminders", lambda: academic_service.scan_reminders(db, current=current)),
        ("morning_greeting", lambda: run_morning_greeting(db, current=current)),
        ("class_reminder", lambda: run_class_reminder(db, current=current)),
        ("silence_recall", lambda: psych_service.run_silence_recall_scan(db, current=current)),
        ("progress_sla", lambda: progress_service.scan_progress_sla(db, current=current)),
        ("guardian_pending", lambda: progress_service.scan_guardian_pending(db, current=current)),
        ("task_reminders", lambda: workspace_service.scan_task_reminders(db, current=current)),
        ("notification_recovery", lambda: notification_service.recover(db, current=current)),
        ("memory_maintenance", lambda: memory_service.maintain(db, current=current)),
    ]
    for name, fn in steps:
        try:
            result[name] = fn()
        except Exception:  # noqa: BLE001
            logger.exception("scheduler step %s failed", name)
            db.rollback()
            result[name] = {"error": "failed"}
    return result


def _loop_tick() -> None:
    from db import SessionLocal

    with SessionLocal() as db:
        try:
            run_scheduler_tick(db)
        except Exception:  # noqa: BLE001
            logger.exception("scheduler tick failed")


def start_scheduler():
    """启动后台调度线程：优先 APScheduler，未安装时退回标准库线程（零额外依赖）。"""
    global _scheduler, _stop_event, _thread
    if not settings.scheduler_enabled:
        return None
    if _scheduler is not None or _thread is not None:
        return _scheduler or _thread
    interval = max(30, settings.scheduler_interval_seconds)
    try:
        from apscheduler.schedulers.background import BackgroundScheduler

        scheduler = BackgroundScheduler(timezone="Asia/Shanghai", daemon=True)
        scheduler.add_job(
            _loop_tick,
            "interval",
            seconds=interval,
            id="qimei_tick",
            replace_existing=True,
            max_instances=1,
        )
        scheduler.start()
        _scheduler = scheduler
        logger.info("qimei scheduler started via APScheduler (interval=%ss)", interval)
        return _scheduler
    except Exception:  # noqa: BLE001 — 未安装 APScheduler 或启动失败时使用内置线程
        import threading

        _stop_event = threading.Event()

        def _run():
            while not _stop_event.wait(interval):
                _loop_tick()

        _thread = threading.Thread(target=_run, name="qimei-scheduler", daemon=True)
        _thread.start()
        logger.info("qimei scheduler started via builtin thread (interval=%ss)", interval)
        return _thread


def stop_scheduler() -> None:
    global _scheduler, _stop_event, _thread
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            logger.exception("scheduler shutdown failed")
        _scheduler = None
    if _stop_event is not None:
        _stop_event.set()
        _stop_event = None
    if _thread is not None:
        _thread.join(timeout=2)
        _thread = None
