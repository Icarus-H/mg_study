"""C1 只使用合成数据、内存数据库和受控回包。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import clients
from config import settings
from db import Base
from deps import AuthUser
from exceptions import ApiError
from models import (
    StudentDocument, StudentDocumentConfirmation, StudentInfo, StudentNotifyOutbox,
    StudentUpsellConsent, StudentUpsellLead, StudentPsychAlert, StudentChatSession,
)
from services import progress_service, upsell_service, chat_service


def ok(**fields):
    return {"code": 0, "message": "ok", "data": fields}


APPROVED = ok(audit_status="approved", audit_log_id=7, audit_model="independent")
SENT = ok(send_status="sent", log_id=8, retry_count=0)
PUSHED = ok(success=True, lead_id=9)


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        schema = MetaData()
        for table in Base.metadata.sorted_tables:
            copy = table.to_metadata(schema)
            if "id" in copy.c and copy.c.id.primary_key:
                copy.c.id.type = Integer()
        schema.create_all(engine)
        self.db = Session(engine, autoflush=False, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.user = AuthUser(11, "one", "One", "student", "student", "student")
        self.student = StudentInfo(id=1, user_id=11, student_no="S1", class_teacher_id=14)
        self.db.add_all([self.student, StudentUpsellConsent(student_id=1, consent=1),
                         StudentDocument(id=1, student_id=1, title="PS", status="pending_student")])
        self.db.commit()
        for ctx in (patch.multiple(settings, mock_base_services=False, zenan_base_url="http://localhost"),
                    patch.object(clients, "_post_json")):
            self.post = ctx.start()
            self.addCleanup(ctx.stop)

    def send(self, uid=11):
        return clients.notify_send(self.db, user_id=uid, notification_type="test",
                                   title="测试", content="测试内容", related_id=1)

    def audit(self):
        return clients.audit_write_or_raise(11, "test", "test", {})

    def test_invalid_envelopes(self):
        positive = {**APPROVED["data"], **SENT["data"], **PUSHED["data"]}
        cases = [{"code": 4001, "data": {}}, ok(), None, [], {}, positive,
                 {"code": 0, "data": []}, {"code": 0, "data": None},
                 {"code": 0, "success": False, "data": positive}]
        cases.extend({"code": c, "data": positive} for c in [False, 0.0, "0", 4001, None])
        for reply in cases:
            with self.subTest(reply=reply):
                self.post.return_value = reply
                with self.assertRaises(ApiError) as err:
                    self.audit()
                self.assertEqual(err.exception.http_status, 503)
                self.assertNotEqual(self.send()["send_status"], "sent")
                self.assertFalse(clients.push_lead_to_zenan({})["success"])

    def test_live_clients_reject_mock_or_degraded_receipts(self):
        positive = {**APPROVED["data"], **SENT["data"], **PUSHED["data"]}
        for flags in ({"mock": True}, {"mock": 0}, {"mock": None},
                      {"is_mock": "false"}, {"is_mock": True}, {"degraded": True},
                      {"source": " mOcK "}, {"audit_source": "MOCK", "mock": False}):
            for outer in (True, False):
                with self.subTest(flags=flags, outer=outer):
                    reply = ok(**positive)
                    (reply if outer else reply["data"]).update(flags)
                    self.post.return_value = reply
                    with self.assertRaises(clients.AuditError) as err:
                        self.audit()
                    self.assertEqual(err.exception.http_status, 503)
                    receipt = self.send()
                    self.assertEqual(receipt["send_status"], "unknown")
                    self.assertIsNone(receipt["log_id"])
                    self.assertFalse(clients.push_lead_to_zenan({})["success"])
        self.post.return_value = ok(**positive, mock=False, is_mock=False,
                                    degraded=False, audit_source="zenan_service")
        self.assertEqual(self.audit()["audit_log_id"], 7)
        self.assertEqual(self.send()["send_status"], "sent")
        self.assertEqual(clients.push_lead_to_zenan({})["zenan_lead_id"], 9)

    def test_partner_policy_denial_is_not_an_outage(self):
        self.post.return_value = {"code": 4003, "data": {"audit_status": "rejected",
                                  "audit_log_id": 7, "audit_reason": "private"}}
        with self.assertRaises(clients.AuditError) as err:
            self.audit()
        self.assertEqual(err.exception.http_status, 403)
        self.assertNotIn("private", str(err.exception))
        self.post.return_value["data"]["audit_status"] = "approved"
        with self.assertRaises(clients.AuditError) as err:
            self.audit()
        self.assertEqual(err.exception.http_status, 503)

    @patch.object(settings, "public_model_enabled", True)
    def test_model_degraded_or_malformed_reply_never_counts_as_live(self):
        def invoke(**fields):
            self.post.return_value = ok(**{"reply": "remote", **fields})
            return clients.llm_invoke("public_study", "如何背单词", fallback_text="local")

        for fields in ({"success": False}, {"success": 1}, {"success": None},
                       {"degraded": True, "is_fallback": False}, {"mock": True},
                       {"reply": ["bad"]}, {"reply": "   "}, {"is_fallback": "false"}):
            with self.subTest(fields=fields):
                self.assertEqual(invoke(**fields)["reply"], "local")
        self.assertEqual(invoke(success=True, degraded=False)["reply"], "remote")
        self.assertIs(invoke(is_fallback=True)["is_fallback"], True)

    def test_scheduled_audit_requires_its_own_numeric_operator(self):
        self.post.return_value = APPROVED
        for invalid in ("", "system", "0", "-5", "1.0", "1_2", "７", str(2**63)):
            with self.subTest(invalid=invalid), patch.object(
                settings, "audit_system_operator_id", invalid
            ):
                with self.assertRaises(clients.AuditError) as err:
                    clients.audit_write_or_raise("system", "test", "test", {})
                self.assertEqual(err.exception.http_status, 503)
                self.post.assert_not_called()
        with patch.object(settings, "audit_system_operator_id", "701"):
            clients.audit_write_or_raise("system", "test", "test", {})
            self.assertEqual(self.post.call_args.args[1]["operator_id"], 701)
            self.audit()
            self.assertEqual(self.post.call_args.args[1]["operator_id"], 11)

    def test_explicit_denials(self):
        self.post.side_effect = [ok(audit_status="rejected"), ok(send_status="failed"),
                                 ok(success=False, lead_id=8)]
        with self.assertRaises(ApiError) as err:
            self.audit()
        self.assertEqual(err.exception.code, 4003)
        receipt = self.send()
        self.assertEqual(receipt["send_status"], "failed")
        self.assertEqual(self.db.get(StudentNotifyOutbox, receipt["outbox_id"]).status, "failed")
        self.assertFalse(clients.push_lead_to_zenan({})["success"])

    def test_required_fields_and_conflicts(self):
        for bad in [None, True, "8", 0, -1, 1.5, 2**63]:
            with self.subTest(bad=bad):
                self.post.side_effect = [ok(audit_status="approved", audit_log_id=bad),
                                         ok(send_status="sent", log_id=bad, retry_count=0),
                                         ok(success=True, lead_id=bad)]
                with self.assertRaises(ApiError):
                    self.audit()
                self.assertNotEqual(self.send()["send_status"], "sent")
                self.assertFalse(clients.push_lead_to_zenan({})["success"])
        for reply in [ok(lead_id=9), ok(success=1, lead_id=9),
                      ok(success=True, status="failed", lead_id=9), ok(success=True, id=9)]:
            self.post.side_effect = None
            self.post.return_value = reply
            self.assertFalse(clients.push_lead_to_zenan({})["success"])

    def test_transport_and_malformed_responses(self):
        for error in [TimeoutError(), ValueError("bad JSON"), OSError("unavailable")]:
            self.post.side_effect = error
            with self.assertRaises(ApiError):
                self.audit()
            receipt = self.send()
            self.assertEqual(receipt["send_status"], "unknown")
            self.assertIsNone(receipt["log_id"])
            self.assertEqual(self.db.get(StudentNotifyOutbox, receipt["outbox_id"]).status, "unknown")
            self.assertFalse(clients.push_lead_to_zenan({})["success"])

    def test_success_and_replayed_notification(self):
        self.post.side_effect = [APPROVED, SENT, PUSHED, SENT, SENT]
        self.assertEqual(self.audit()["audit_log_id"], 7)
        first = self.send()
        self.assertEqual(first["send_status"], "sent")
        self.assertEqual(clients.push_lead_to_zenan({})["zenan_lead_id"], 9)
        self.assertEqual(self.send()["outbox_id"], first["outbox_id"])
        self.assertNotEqual(self.send(12)["send_status"], "sent")
        self.assertEqual(len(self.db.scalars(select(StudentNotifyOutbox).filter_by(status="sent")).all()), 1)

    def test_scheduled_failures_survive_session_close(self):
        from datetime import datetime
        from services import scheduler_service
        self.post.return_value = ok(send_status="failed")
        with patch.multiple(settings, workdays=[1], morning_greeting_time="07:00", class_reminder_time="07:50"):
            for fn, minute in [(scheduler_service.run_morning_greeting, 0), (scheduler_service.run_class_reminder, 50)]:
                result = fn(self.db, current=datetime(2026, 4, 6, 7, minute))
                self.assertEqual(result["sent"], 0)
                self.db.rollback()
        self.assertEqual(self.db.scalars(select(StudentNotifyOutbox.status)).all(), ["failed", "failed"])

    def test_caller_controls_commit(self):
        self.post.return_value = SENT
        self.send()
        self.db.rollback()
        self.assertIsNone(self.db.scalar(select(StudentNotifyOutbox)))

    def test_document_denied_before_notify_then_recover(self):
        self.post.side_effect = lambda url, payload: ok(audit_status="rejected") if "audit" in url else SENT
        with self.assertRaises(ApiError):
            progress_service.confirm_document(self.db, self.user, 1, action="confirm")
        self.db.rollback()
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.db.get(StudentDocument, 1).status, "pending_student")
        self.assertIsNone(self.db.scalar(select(StudentDocumentConfirmation)))
        self.post.side_effect = [APPROVED, ok(send_status="failed")]
        result = progress_service.confirm_document(self.db, self.user, 1, action="confirm")
        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(self.db.scalar(select(StudentNotifyOutbox)).status, "failed")

    def test_lead_audit_precedes_dispatch_and_manual_retry(self):
        self.post.side_effect = [APPROVED, ok(audit_status="rejected")]
        with self.assertRaises(ApiError):
            upsell_service.create_lead(self.db, self.user, self.student)
        self.db.rollback()
        self.assertTrue(all("audit" in c.args[0] for c in self.post.call_args_list))
        self.assertIsNone(self.db.scalar(select(StudentUpsellLead)))
        self.post.side_effect = [APPROVED, APPROVED, ok(success=False)]
        result = upsell_service.create_lead(self.db, self.user, self.student)
        self.assertEqual(result["lead"]["status"], "push_failed")
        lead_id = result["lead"]["id"]
        self.post.side_effect = [APPROVED, PUSHED]
        for _ in range(2):
            result = upsell_service.manual_push_lead(self.db, self.user, lead_id)
            self.assertEqual(result["lead"]["zenan_lead_id"], 9)
        self.assertEqual(sum("crm" in c.args[0] for c in self.post.call_args_list), 2)

    def test_lead_scope_and_withdrawal_visibility(self):
        from models import SysUser
        self.db.add(SysUser(id=11, username="student11", real_name="Student", user_type="student",
                            contact_info="user@example.org"))
        self.db.commit()
        self.post.return_value = APPROVED
        lead = upsell_service.create_lead(self.db,self.user,self.student,attempt_push=False,note="意向说明")["lead"]
        outsider = AuthUser(35,"outsider","O","employee","sales","sales")
        manager = AuthUser(36,"manager","M","employee","manager","manager")
        self.assertFalse(upsell_service.list_leads(self.db, outsider))
        with self.assertRaises(ApiError):
            upsell_service.manual_push_lead(self.db, outsider, lead["id"])
        self.assertEqual(len(upsell_service.list_leads(self.db,manager)),1)
        upsell_service.set_consent(self.db,self.user,self.student,consent=False)
        self.assertFalse(upsell_service.list_leads(self.db,manager))
        self.assertEqual(upsell_service.list_leads(self.db,self.user)[0]["status"], "opted_out")

    def test_reconsent_does_not_revive_opted_out_lead(self):
        self.post.return_value = APPROVED
        lead = upsell_service.create_lead(self.db, self.user, self.student, attempt_push=False)["lead"]
        upsell_service.set_consent(self.db, self.user, self.student, consent=False)
        upsell_service.set_consent(self.db, self.user, self.student, consent=True)
        self.post.reset_mock()
        result = upsell_service.manual_push_lead(self.db, self.user, lead["id"])
        self.assertEqual(result["lead"]["status"], "opted_out")
        self.assertFalse(result["push_result"]["success"])
        self.post.assert_not_called()

    def test_same_batch_conflict_and_blocked_replay(self):
        self.db.add_all([StudentUpsellLead(student_id=1, status="pending_push") for _ in range(2)])
        self.db.commit()
        self.post.side_effect = [APPROVED, APPROVED, APPROVED, PUSHED, PUSHED]
        res = upsell_service.set_consent(self.db, self.user, self.student, consent=True)
        self.assertEqual([row["status"] for row in res["pushed_leads"]], ["pushed", "push_unknown"])
        replay = upsell_service.manual_push_lead(self.db, self.user, res["pushed_leads"][1]["lead_id"])
        self.assertFalse(replay["push_result"]["success"])
        self.assertEqual(self.post.call_count, 5)

    def test_notification_failure_never_claims_contact(self):
        self.post.side_effect = [APPROVED, APPROVED, ok(send_status="failed")]
        with patch("services.psych_service.resolve_handover_target",
                   return_value=(type("Staff", (), {"id": 14, "real_name": "test"})(), "consultant")):
            result = chat_service.handle_chat(self.db, self.user, content="我想自杀", language="zh")
        self.assertFalse(result["risk"]["teacher_notified"])
        self.assertNotIn("已通知", result["reply"])
        self.assertEqual(self.post.call_count, 3)
        self.assertEqual(self.db.scalars(select(StudentNotifyOutbox.status)).all(), ["failed"])

    def test_urgent_help_remains_available(self):
        for bad in [TimeoutError(), ok(audit_status="rejected")]:
            self.post.side_effect = [bad]
            result = chat_service.handle_chat(self.db, self.user, content="我想自杀", language="zh")
            self.assertTrue(result["resources"])
            self.assertFalse(result["risk"]["teacher_notified"])
            self.assertIn("未能", result["reply"])
            self.assertIsNone(self.db.scalar(select(StudentPsychAlert)))
            self.assertIsNone(self.db.scalar(select(StudentChatSession)))


if __name__ == "__main__":
    unittest.main()
