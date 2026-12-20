import logging

from fastapi import HTTPException
from pymysql import MySQLError

from app.core.config import settings
from app.core.db import transaction
from app.repositories import reminders as repo
from app.repositories.business import LEAVE, TICKET
from app.services.business import inform


def scan(db):
    counts = {"leave_approval": 0, "complaint_follow": 0}
    for table, kind, label in (
        (LEAVE, "leave_approval", "请假审批超时"),
        (TICKET, "complaint_follow", "投诉待跟进"),
    ):
        for row in repo.overdue(db, table):
            escalated = row.get("escalated_level", 0) >= 1
            uid = row["recipient"]
            if escalated:
                uid = repo.supervisor(db, row["student_id"]) or uid
            title = f"{'投诉已升级' if escalated else label} #{row['id']}"
            if not inform(
                db, uid, table, row["id"], title, "已超过处理时限，请尽快跟进。", kind
            ):
                continue  # 未入队时保留原级别，下次扫描仍可催办。
            repo.remind(db, table, row, uid, kind, title, escalated)
            counts[kind] += 1
    return counts


def run(stop):
    while settings.scan_interval and not stop.wait(settings.scan_interval):
        try:
            with transaction() as db:
                scan(db)
        except (MySQLError, HTTPException) as exc:
            logging.getLogger(__name__).error("超时扫描失败 (%s)", type(exc).__name__)
