# -*- coding: utf-8 -*-
"""调度与心理关怀（每日问候/打卡提醒/沉默召回）端到端验证。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta

from sqlalchemy import func, select

from db import SessionLocal
from models import (
    StudentInfo,
    StudentNotifyOutbox,
    StudentPsychProfile,
)
from services import psych_service, scheduler_service
from utils import now


def out(*args):
    print(*args, flush=True)


def main():
    with SessionLocal() as db:
        students = db.scalars(select(StudentInfo).order_by(StudentInfo.id)).all()
        profiles = {p.student_id: p for p in db.scalars(select(StudentPsychProfile)).all()}
        for st in students:
            p = profiles.get(st.id)
            if p is None:
                p = psych_service.get_or_create_profile(db, st.id)
                profiles[st.id] = p
            p.last_morning_greeting_date = None
            p.last_class_reminder_date = None
            p.last_silence_recall_time = None
            db.add(p)
        db.commit()

        def count_type(t: str, since_id: int = 0) -> int:
            return int(
                db.scalar(
                    select(func.count()).select_from(StudentNotifyOutbox).where(
                        StudentNotifyOutbox.notification_type == t,
                        StudentNotifyOutbox.id > since_id,
                    )
                )
                or 0
            )

        max_id = int(db.scalar(select(func.max(StudentNotifyOutbox.id))) or 0)

        # 工作日 07:00 每日问候
        c = datetime(2026, 12, 17, 7, 0)  # 周四
        r1 = scheduler_service.run_morning_greeting(db, current=c)
        out("morning greeting (Thu 07:00):", r1)
        r2 = scheduler_service.run_morning_greeting(db, current=c)
        out("morning greeting again same day:", r2)
        n = count_type("morning_greeting", max_id)
        out("morning_greeting notifications:", n)
        row = db.scalar(
            select(StudentNotifyOutbox)
            .where(StudentNotifyOutbox.notification_type == "morning_greeting")
            .order_by(StudentNotifyOutbox.id.desc())
            .limit(1)
        )
        if row:
            out("greeting content sample:", row.content[:160])

        # 非工作时间不触发
        r = scheduler_service.run_morning_greeting(db, current=datetime(2026, 12, 17, 7, 1))
        out("morning greeting wrong time:", r)
        r = scheduler_service.run_morning_greeting(db, current=datetime(2026, 12, 19, 7, 0))
        out("morning greeting weekend:", r)

        # 07:50 打卡提醒
        c2 = datetime(2026, 12, 17, 7, 50)
        r3 = scheduler_service.run_class_reminder(db, current=c2)
        out("class reminder (Thu 07:50):", r3)
        r4 = scheduler_service.run_class_reminder(db, current=c2)
        out("class reminder again:", r4)
        out("class_reminder notifications:", count_type("class_reminder", max_id))

        # 7 天沉默召回：把 3 号学生的最近互动时间设为 8 天前
        st3 = db.get(StudentInfo, 3)
        p3 = psych_service.get_or_create_profile(db, st3.id)
        p3.last_interaction_time = now() - timedelta(days=8)
        db.add(p3)
        db.commit()
        d = datetime(2026, 12, 17, 9, 0)
        r5 = scheduler_service.run_scheduler_tick(db, current=d)
        out("scheduler tick result:", r5)
        out("silence_recall notifications:", count_type("silence_recall", max_id))
        row = db.scalar(
            select(StudentNotifyOutbox)
            .where(StudentNotifyOutbox.notification_type == "silence_recall")
            .order_by(StudentNotifyOutbox.id.desc())
            .limit(1)
        )
        if row:
            out("silence content sample:", row.content[:200])

        # 清理：把学生 1 的情绪追问日期清空，便于接着通过 API 验证追问内容
        p1 = profiles.get(1)
        if p1 is not None:
            p1.last_mood_check_date = None
            db.add(p1)
            db.commit()
        out("done")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
