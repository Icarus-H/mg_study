"""C2 回归。使用临时 SQLite 文件及合成回包，无外部依赖。"""
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import clients
import models
from config import settings
from db import Base
from deps import AuthUser
from exceptions import ApiError
from models import (
    AcademicDeadline, StudentApplicationTask, StudentChargeItem, StudentDeadlineReminderLog,
    StudentInfo, StudentNotifyOutbox, SysUser,
)
from services import academic_service as academic, fee_service as fees, workspace_service as workspace
from utils import now


def reply(status, **data):
    return {"code": 0, "data": {"send_status": status, "retry_count": 0, **data}}


SENT = reply("sent", log_id=501)
REFUSED = reply("failed", accepted=False)
ACCEPTED = reply("accepted", log_id=501)


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.engine = create_engine("sqlite:///" + str(Path(temp.name) / "test.db"),
                                    connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        schema = MetaData()
        for table in Base.metadata.sorted_tables:
            copy = table.to_metadata(schema)
            if "id" in copy.c and copy.c.id.primary_key:
                copy.c.id.type = Integer()
        schema.create_all(self.engine)
        self.db = self.session()
        self.addCleanup(self.db.close)
        self.student = AuthUser(1, "student", "S", "student", "student", "student")
        self.manager = AuthUser(2, "manager", "M", "employee", "manager", "manager")
        self.t = now().replace(hour=9, minute=0, second=0, microsecond=0)
        self.deadline = AcademicDeadline(id=1, student_id=1, deadline_type="exam", title="考试",
                                         deadline=self.t + timedelta(days=1), reminder_days=[1])
        self.task = StudentApplicationTask(id=1, student_id=1, owner_id=1, title="补交材料",
                                           due_at=self.t + timedelta(hours=1))
        self.db.add_all([SysUser(id=1, username="s", real_name="s", user_type="student"),
                         StudentInfo(id=1, user_id=1, student_no="S1"), self.deadline, self.task])
        self.db.commit()
        self.responses = []
        self.sent = []
        self.approved = True
        for ctx in (patch.multiple(settings, mock_base_services=False, audit_system_operator_id="701"),
                    patch.object(clients, "_post_json", side_effect=self.transport)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def session(self):
        return Session(self.engine, autoflush=False, expire_on_commit=False)

    def transport(self, url, body):
        if url.endswith("/audit/check"):
            return {"code": 0, "data": {"audit_status": "approved" if self.approved else "rejected",
                                        "audit_log_id": 73}}
        self.sent.append(body)
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def events(self):
        self.db.expire_all()
        return self.db.scalars(select(models.StudentNotifyEvent).order_by(models.StudentNotifyEvent.id)).all()

    def charge(self):
        return fees.create_charge(self.db, self.manager, {
            "student_id": 1, "item_name": "邮寄", "charge_type": "extra", "amount": 45,
        })["charge"]

    def check_receipt(self, event, outcome, log_id=None, *, actor=None, attempt=None):
        from services import notification_service
        return notification_service.reconcile(self.db, actor or self.manager, event.id,
            attempt=event.attempts if attempt is None else attempt, outcome=outcome,
            log_id=log_id, reference="CASE-001")

    def test_task_failure_does_not_count(self):
        self.responses = [REFUSED]
        self.assertEqual(workspace.scan_task_reminders(self.db)["sent"], 0)
        self.db.refresh(self.task)
        self.assertIsNone(self.task.reminder_sent_date)

    def test_fee_failure_blocks_ack_and_manual_override(self):
        self.responses = [REFUSED]
        charge = self.charge()
        self.assertEqual(charge["status"], "pending")
        self.assertFalse(charge["notified_before_charge"])
        self.assertIsNone(charge["notified_at"])
        with self.assertRaises(ApiError):
            fees.ack_charge(self.db, self.student, charge["id"])
        for status in ("notified", "confirmed", "paid"):
            with self.assertRaises(ApiError):
                fees.update_charge(self.db, self.manager, charge["id"], {"status": status})

    def test_deadline_retries_only_refused_same_day(self):
        self.responses = [REFUSED, SENT]
        self.assertEqual(academic.scan_reminders(self.db, current=self.t)["sent"], 0)
        self.assertEqual(academic.scan_reminders(self.db, current=self.t)["sent"], 0)
        self.assertEqual(academic.scan_reminders(self.db, current=self.t + timedelta(minutes=10))["sent"], 1)
        self.assertEqual(academic.scan_reminders(self.db, current=self.t + timedelta(minutes=15))["sent"], 0)
        self.assertEqual(len(self.sent), 2)
        event, = self.events()
        self.assertEqual((event.status, event.attempts, event.log_id), ("sent", 2, 501))
        log, = self.db.scalars(select(StudentDeadlineReminderLog)).all()
        self.assertEqual(log.status, "sent")
        self.assertEqual(self.deadline.status, "reminded")

    def test_legacy_failed_deadline_requires_check(self):
        self.db.add(StudentDeadlineReminderLog(deadline_id=1, student_id=1, sent_date=self.t.date(),
                                               remind_days_before=1, status="failed"))
        self.db.commit()
        academic.scan_reminders(self.db)
        self.assertEqual(self.sent, [])
        event, = self.events()
        self.assertEqual(event.status, "unknown")
        self.check_receipt(event, "not_accepted")
        self.responses = [SENT]
        self.assertEqual(academic.scan_reminders(self.db)["sent"], 1)

    def test_unknown_needs_evidence_then_fee_can_be_confirmed(self):
        self.responses = [TimeoutError()]
        item = self.charge()
        from services import notification_service as delivery
        delivery.recover(self.db, current=now() + timedelta(hours=1))
        event, = self.events()
        self.assertEqual((event.status, len(self.sent)), ("unknown", 1))
        with self.assertRaises(ApiError):
            self.check_receipt(event, "sent", 501, actor=self.student)
        with self.assertRaises(ApiError):
            self.check_receipt(event, "sent")
        self.check_receipt(event, "sent", 501)
        self.check_receipt(event, "sent", 501)
        with self.assertRaises(ApiError):
            self.check_receipt(event, "not_accepted")
        ack = fees.ack_charge(self.db, self.student, item["id"])["charge"]
        self.assertEqual(ack["status"], "confirmed")
        self.assertTrue(ack["notified_before_charge"])
        self.assertEqual(len(self.sent), 1)

    def test_late_receipt_cannot_mark_cancelled_task(self):
        self.responses = [ACCEPTED]
        workspace.scan_task_reminders(self.db, current=self.t)
        event, = self.events()
        self.task.status = "cancelled"
        self.db.commit()
        self.check_receipt(event, "sent", 501)
        self.db.refresh(self.task)
        self.assertIsNone(self.task.reminder_sent_date)
        self.assertEqual(event.status,"sent")

    def test_accepted_is_not_sent_or_retried(self):
        self.responses = [ACCEPTED]
        result = workspace.scan_task_reminders(self.db, current=self.t)
        self.assertEqual((result["sent"], result["accepted"]), (0, 1))
        workspace.scan_task_reminders(self.db, current=self.t + timedelta(hours=1))
        event, = self.events()
        self.assertEqual((event.status, len(self.sent)), ("accepted", 1))
        self.assertIsNone(self.task.reminder_sent_date)
        for outcome, log_id in [("not_accepted", None), ("sent", 888)]:
            with self.assertRaises(ApiError):
                self.check_receipt(event, outcome, log_id)
        self.check_receipt(event, "sent", 501)
        self.db.refresh(self.task)
        self.assertEqual(self.task.reminder_sent_date, self.t.date())

    def test_center_channel_failure_and_ambiguous_failure_no_auto_retry(self):
        self.responses = [reply("failed", log_id=42), reply("failed")]
        for scan in (academic.scan_reminders, workspace.scan_task_reminders):
            for n in [0, 10, 20]:
                self.assertEqual(scan(self.db, current=self.t + timedelta(minutes=n))["sent"], 0)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual([e.status for e in self.events()], ["failed", "failed"])
        with self.assertRaises(ApiError):
            self.check_receipt(self.events()[0], "not_accepted")

    def test_fee_recovery_stale_receipt_and_duplicate_log(self):
        from services import notification_service as delivery
        self.responses = [REFUSED, SENT, SENT]
        item = self.charge()
        delivery.recover(self.db, current=now() + timedelta(minutes=10))
        self.db.expire_all()
        self.assertEqual(self.db.get(StudentChargeItem, item["id"]).status, "notified")
        with self.assertRaises(ApiError):
            self.check_receipt(self.events()[0], "sent", 501, attempt=1)
        other = self.charge()
        self.assertFalse(other["notified_before_charge"])
        self.assertEqual(self.events()[-1].status, "unknown")

    def test_expired_hidden_and_cancelled_not_compensated(self):
        from services import notification_service as delivery
        self.responses = [REFUSED, REFUSED, REFUSED]
        workspace.scan_task_reminders(self.db, current=self.t)
        academic.scan_reminders(self.db, current=self.t)
        item = self.charge()
        self.task.student_visible = 0
        self.deadline.reminder_enabled = 0
        self.db.commit()
        fees.update_charge(self.db, self.manager, item["id"], {"status": "cancelled"})
        delivery.recover(self.db, current=now() + timedelta(hours=12))
        self.assertEqual(len(self.sent), 3)
        self.assertTrue(all(e.status == "obsolete" for e in self.events()))

    def test_no_dispatch_on_audit_rejection(self):
        self.approved = False
        with self.assertRaises(ApiError):
            academic.scan_reminders(self.db, current=self.t)
        self.db.rollback()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.events(), [])

    def test_interrupted_dispatch_quarantined_after_restart(self):
        from services import notification_service as delivery
        with patch.object(delivery, "notify_send", side_effect=RuntimeError("simulated interruption")):
            with self.assertRaises(RuntimeError):
                workspace.scan_task_reminders(self.db, current=self.t)
        self.db.close()
        with self.session() as restarted:
            delivery.recover(restarted, current=self.t + timedelta(minutes=20))
            workspace.scan_task_reminders(restarted, current=self.t + timedelta(minutes=25))
            event = restarted.scalar(select(models.StudentNotifyEvent))
            self.assertEqual(event.status, "unknown")
            self.assertIsNone(restarted.get(StudentApplicationTask, 1).reminder_sent_date)
        self.assertFalse(self.sent)

    def test_retry_limit_and_manual_resume(self):
        from services import notification_service as delivery
        self.responses = [REFUSED] * 3 + [SENT]
        self.charge()
        for hours in (1, 2, 3, 4):
            delivery.recover(self.db, current=now() + timedelta(hours=hours))
        event, = self.events()
        self.assertEqual(len(self.sent), 3)
        self.assertEqual((event.status, event.next_at), ("not_accepted", None))
        self.check_receipt(event, "not_accepted")
        delivery.recover(self.db, current=now() + timedelta(hours=5))
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(self.events()[0].status, "sent")

    def test_out_of_order_accepted_then_failed_then_sent(self):
        self.responses = [ACCEPTED]
        charge = self.charge()
        event, = self.events()
        self.check_receipt(event, "failed", 501)
        self.assertFalse(self.db.get(StudentChargeItem, charge["id"]).notified_before_charge)
        self.check_receipt(event, "sent", 501)
        self.assertTrue(self.db.get(StudentChargeItem, charge["id"]).notified_before_charge)
        with self.assertRaises(ApiError):
            self.check_receipt(event, "failed", 501)
        self.assertEqual(len(self.sent), 1)

    def test_cancelled_charge_cannot_be_reopened_by_late_receipt(self):
        self.responses = [TimeoutError()]
        item = self.charge()
        fees.update_charge(self.db, self.manager, item["id"], {"status": "cancelled"})
        self.check_receipt(self.events()[0], "sent", 501)
        self.db.expire_all()
        row = self.db.get(StudentChargeItem, item["id"])
        self.assertEqual(row.status, "cancelled")
        self.assertFalse(row.notified_before_charge)

    def test_unrelated_receipt_number_rejected(self):
        self.responses = [SENT, TimeoutError()]
        clients.notify_send(self.db, user_id=1, notification_type="some_other_event", title="A", content="B")
        self.db.commit()
        self.charge()
        with self.assertRaises(ApiError):
            self.check_receipt(self.events()[0], "sent", 501)

    def test_reconciliation_rejected_by_audit(self):
        from services import notification_service as delivery
        self.responses = [TimeoutError()]
        self.charge()
        self.approved = False
        with self.assertRaises(ApiError):
            self.check_receipt(self.events()[0], "sent", 501)
        with self.assertRaises(ApiError):
            delivery.list_events(self.db, self.student)
        self.assertEqual(self.events()[0].status, "unknown")
        self.assertEqual(len(delivery.list_events(self.db, self.manager, status="unknown")["items"]), 1)

    def test_duplicate_receipts_across_scans_and_history(self):
        from services import notification_service as delivery
        self.responses = [REFUSED, SENT]
        self.charge()
        delivery.recover(self.db, current=now() + timedelta(hours=1))
        item = delivery.list_events(self.db, self.manager, event_id=self.events()[0].id)["items"][0]
        self.assertEqual([r["send_status"] for r in item["receipts"]], ["not_accepted", "sent"])
        self.assertNotIn("content", str(item))
        self.assertNotIn("邮寄", str(item))

    def test_legacy_mock_is_not_real_authorization(self):
        self.responses = [TimeoutError()]
        with patch.object(settings, "mock_base_services", True):
            charge = self.charge()
            self.assertTrue(charge["notified_before_charge"])
        with self.assertRaises(ApiError):
            fees.ack_charge(self.db, self.student, charge["id"])

    def test_malformed_rejection_is_not_retryable(self):
        from services import notification_service as delivery
        self.responses = [reply("sent", accepted=False, log_id=5),
                          reply("failed", accepted=False, log_id=6),
                          reply("failed", accepted="false")]
        for _ in range(3):
            self.charge()
        delivery.recover(self.db, current=now() + timedelta(hours=1))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual([e.status for e in self.events()], ["unknown"] * 3)

    def test_concurrent_scans(self):
        for index, scan in enumerate((academic.scan_reminders, workspace.scan_task_reminders)):
            barrier = threading.Barrier(2)
            self.responses = [reply("sent", log_id=701 + index)]
            def worker():
                with self.session() as session:
                    barrier.wait(timeout=5)
                    return scan(session, current=self.t)["sent"]
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: worker(), range(2)))
            self.assertEqual(sum(results), 1)
            self.assertEqual(len(self.sent), index + 1)
            # 每轮从独立事务读取两个扫描器提交的最终结果。
            with self.session() as reader:
                events = reader.scalars(select(models.StudentNotifyEvent)).all()
                self.assertEqual(len(events), index + 1)
                self.assertEqual({e.log_id for e in events}, set(range(701, 702 + index)))
                self.assertTrue(all(e.status == "sent" for e in events))


if __name__ == "__main__":
    unittest.main()
