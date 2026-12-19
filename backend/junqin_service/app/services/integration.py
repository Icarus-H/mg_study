"""Transactional outbox. No external calls occur inside a business transaction."""

import hashlib
import logging
from threading import Event

from pymysql.err import MySQLError

from app.adapters.base import BaseConnectorAdapter
from app.adapters.wechat import WechatMpAdapter
from app.core.config import settings
from app.core.db import transaction
from app.repositories import integration as repo

logger = logging.getLogger(__name__)


def enqueue(
    db, connector_code, biz_type, biz_id, action, payload, idempotency_key=None
):
    key = (
        idempotency_key
        or hashlib.sha256(
            f"{connector_code}:{biz_type}:{biz_id}:{action}".encode()
        ).hexdigest()
    )
    return repo.insert_job(db, connector_code, biz_type, biz_id, action, payload, key)


def process_one() -> bool:
    with transaction() as db:
        job = repo.claim(db)
    if not job:
        return False

    adapter_type = (
        WechatMpAdapter
        if job["connector_code"] == "wechat_mp"
        else BaseConnectorAdapter
    )
    adapter = adapter_type(job["config"], job["retry_count"])
    attempt = adapter.execute_with_resilience(
        job["idempotency_key"], job["biz_type"], job["biz_id"], job["payload"]
    )
    with transaction() as db:
        repo.record_attempt(
            db,
            job,
            attempt.status,
            attempt.latency_ms,
            attempt.error,
            attempt.retry_delay_us,
        )
    return True


def run_worker(stop_event: Event):
    while not stop_event.is_set():
        try:
            if not process_one():
                stop_event.wait(0.2)
        except (MySQLError, OSError, ValueError) as exc:
            logger.error("同步队列暂不可用，稍后重试 (%s)", type(exc).__name__)
            stop_event.wait(2)


def health(db):
    rows = repo.health(db)
    for row in rows:
        if (
            row["connector_code"] == "wechat_mp"
            and settings.wechat_mode == "WECHAT_SANDBOX"
        ):
            row["mode"] = settings.wechat_mode
    return {"connectors": rows}


def manual_sync(db, request):
    code = request.connector_code
    key = f"manual:{code}:{request.idempotency_key}"
    job_id = enqueue(db, code, "manual", 0, "probe", {}, key)
    return repo.log_by_id(db, job_id)


# Receipts remain valid when the corresponding record has progressed since dispatch.
_TRANSITIONS = {
    "student_admin_service": {
        "pending": {"approved", "rejected", "cancelled", "returned"},
        "approved": {"returned"},
    },
    "student_feedback_ticket": {
        "pending": {"processing", "resolved", "closed"},
        "processing": {"resolved", "closed"},
        "resolved": {"closed"},
    },
}


def _consistent(row):
    table = row["biz_type"]
    if table in ("manual", "remote_notify"):
        return True
    current, sent = row["local_status"], row["sent_status"]
    if table == "notification_log":
        return current == ("sent" if row["status"] == "success" else "failed")
    if not current:
        return False
    return (
        not sent
        or current == sent
        or table == "student_score"
        or current in _TRANSITIONS[table].get(sent, ())
    )


def reconcile(db, code=None):
    counts = {"matched": 0, "mismatch": 0, "requeued": 0}
    for row in repo.receipts(db, code):
        consistent = _consistent(row)
        state = "matched" if consistent and row["status"] == "success" else "mismatch"
        counts[state] += 1
        if consistent and row["status"] == "failed":
            repo.requeue(db, row)
            counts["requeued"] += 1
        elif state != row["reconcile_status"]:
            repo.mark_receipt(db, row["id"], state)
    return counts
