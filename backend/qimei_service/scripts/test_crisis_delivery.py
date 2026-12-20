"""合成会话，禁止访问真实通知、审计或模型。"""
import json
import unittest
from urllib.error import HTTPError
from unittest.mock import patch
import test_assistant_boundaries as base
import test_service_receipts as fixture
from config import settings
from models import StudentNotifyOutbox, StudentPsychAlert, StudentHumanHandover


class CrisisDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.original_post = base.clients._post_json
        base.AssistantTest.setUp(self)

    ask = base.AssistantTest.ask
    rows = base.AssistantTest.rows

    def test_crisis_audit_down(self):
        with patch.object(settings, "mock_base_services", False):
            self.post.side_effect = TimeoutError
            result = self.ask("抑郁自杀")
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.post.call_args.args[1]["target_table"], "student_psych_alert")
        self.assertFalse(result["risk"]["teacher_notified"])
        self.assertFalse(self.rows(StudentPsychAlert))
        self.assertIn("未能", result["reply"])
        self.assertEqual(result["data"]["reason"], "audit_unavailable")
        self.assertIn("陪", result["reply"])

    def test_pending_crisis_retries_only_explicit_refusal(self):
        with patch.object(settings, "mock_base_services", False):
            self.post.side_effect = [fixture.APPROVED, fixture.APPROVED,
                fixture.ok(send_status="not_accepted", accepted=False)]
            first = self.ask("抑郁自杀")
            self.assertFalse(first["risk"]["teacher_notified"])
            self.assertFalse([x for x in self.rows(StudentNotifyOutbox) if x.user_id == self.user.id])
            self.post.reset_mock()
            self.post.side_effect = [fixture.APPROVED, fixture.SENT,
                                     fixture.ok(log_id=9, send_status="sent", retry_count=0)]
            second = self.ask("抑郁自杀")
            self.assertTrue(second["risk"]["teacher_notified"])
            self.assertEqual(len(self.rows(StudentHumanHandover)), 1)
            payloads = [call.args[1] for call in self.post.call_args_list[1:]]
            self.assertEqual([p["user_id"] for p in payloads], [14, self.user.id])
            self.assertEqual(payloads[1]["notification_type"], "human_handover_started")
            self.assertEqual(payloads[1]["related_id"], first["risk"]["handover"]["handover_id"])
            self.assertIn("尚未确认接单", payloads[1]["content"])
            self.assertNotIn("自杀", payloads[1]["content"])
            self.post.reset_mock()
            self.post.side_effect = AssertionError("no resend")
            self.ask("抑郁自杀")
            self.post.assert_not_called()

    def test_new_crisis_after_closed_handover_reuses_alert_only(self):
        staff = fixture.AuthUser(14, "owner", "Owner", "employee", "teacher", "teacher")
        with patch.object(settings, "mock_base_services", False):
            self.post.side_effect = [fixture.APPROVED, fixture.APPROVED, fixture.SENT,
                                     fixture.ok(log_id=9, send_status="sent", retry_count=0),
                                     fixture.APPROVED, fixture.APPROVED]
            first = self.ask("抑郁自杀")["risk"]["handover"]["handover_id"]
            base.psych.close_handover(self.db, staff, first, status="accepted")
            self.assertEqual(self.ask("我想自杀")["risk"]["handover"]["status"], "accepted")
            base.psych.close_handover(self.db, staff, first, status="closed")
            self.post.reset_mock()
            self.post.side_effect = [fixture.APPROVED,
                                     fixture.ok(log_id=10, send_status="sent", retry_count=0),
                                     fixture.ok(log_id=11, send_status="sent", retry_count=0)]
            again = self.ask("我又想自杀了")["risk"]
            self.assertTrue(again["teacher_notified"])
            second = again["handover"]["handover_id"]
            self.assertNotEqual(first, second)
            self.assertEqual(self.post.call_args_list[0].args[1]["target_table"], "student_human_handover")
            self.assertEqual(self.post.call_args_list[1].args[1]["related_id"], second)
            self.assertEqual(self.ask("抑郁自杀")["risk"]["handover"]["handover_id"], second)
            self.assertEqual(self.post.call_count, 3)
            self.assertEqual(len(self.rows(StudentPsychAlert)), 1)
            self.assertEqual(len(self.rows(StudentHumanHandover)), 2)

    def test_crisis_unknown_never_replays_or_claims_delivery(self):
        with patch.object(settings, "mock_base_services", False):
            self.post.side_effect = [fixture.APPROVED, fixture.APPROVED, TimeoutError()]
            self.ask("抑郁自杀")
            result = self.ask("抑郁自杀")
            self.assertEqual(self.post.call_count, 3)
            self.assertFalse(result["risk"]["teacher_notified"])
            self.assertEqual(result["risk"]["handover"]["dispatch_status"], "unknown")

    def test_notification_request_contract(self):
        self.post.return_value = fixture.ok(log_id=8, send_status="sent", retry_count=0,
            deliveries=[dict(log_id=8, channel="system", send_status="sent", mock=True)])
        with patch.object(settings, "mock_base_services", False):
            receipt = base.clients.notify_send(self.db, user_id=14, notification_type="human_handover",
                title="合成", content="合成", target_url="/qimei/?view=risk&handover_id=7",
                related_type="student_human_handover", related_id=7, urgent=True)
        self.assertEqual(receipt["send_status"], "unknown")
        body = self.post.call_args.args[1]
        self.assertEqual(body["target_url"], "/qimei/")
        self.assertEqual(body["related_id"], 7)
        self.assertEqual(body["priority"], "urgent")
        self.assertEqual(body["notification_type"], "psych_alert")
        self.assertEqual(body["idempotency_key"], "qimei:human_handover:7:14")

    def test_pending_is_distinct_from_rejection_and_service_failure(self):
        for code, status, reason in [(4003, "pending", "audit_pending"),
                                     (4003, "rejected", "audit_rejected"),
                                     (5000, "pending", "audit_unavailable")]:
            with self.subTest(status=status, code=code), patch.object(settings, "mock_base_services", False):
                self.post.reset_mock()
                self.post.return_value = {"code": code, "data": {"audit_status": status, "audit_log_id": 9}}
                result = self.ask("抑郁自杀")
                self.assertEqual(result["data"]["reason"], reason)
                self.assertFalse(result["risk"]["teacher_notified"])
                self.assertFalse(self.rows(StudentPsychAlert))
                self.assertFalse(self.rows(StudentHumanHandover))
                self.assertFalse(self.rows(StudentNotifyOutbox))
                self.assertEqual(self.post.call_count, 1)
                self.assertIn("尚未通知", result["reply"])

    def test_crisis_audit_evidence_and_second_gate(self):
        with patch.object(settings, "mock_base_services", False):
            pending = {"code": 4003, "data": {"audit_status": "pending", "audit_log_id": 13}}
            self.post.side_effect = [fixture.APPROVED, pending]
            result = self.ask("抑郁自杀，PRIVATE_MARKER")
        self.assertEqual(self.post.call_count, 2)
        for call, table in zip(self.post.call_args_list, ("student_psych_alert", "student_human_handover")):
            body = call.args[1]
            self.assertEqual(body["target_table"], table)
            self.assertNotIn("target_id", body)
            self.assertNotIn("PRIVATE_MARKER", json.dumps(body))
            self.assertNotIn("自杀", json.dumps(body, ensure_ascii=False))
            data = body["payload"]
            self.assertEqual(data["scope"], {"table": table, "action": "insert", "max_rows": 1, "student_id": 1})
            self.assertTrue(data["permission_check"]["operator_is_student_owner"])
            self.assertFalse(data["confirmation"]["confirmed"])
            self.assertEqual(data["after"]["status"], "pending")
        self.assertEqual(result["data"]["reason"], "audit_pending")
        self.assertFalse(self.rows(StudentPsychAlert))
        self.assertFalse(self.rows(StudentHumanHandover))
        self.assertFalse(self.rows(StudentNotifyOutbox))

    def test_service_key_only_on_notify(self):
        with patch.object(settings, "wenhao_notify_key", "fixture"), \
                patch.object(settings, "wenhao_base_url", "http://127.0.0.1:8004"):
            for path, expected in [("/api/wenhao/notify/send", "fixture"), ("/api/junjie/audit/check", None)]:
                with self.assertRaises(OSError):
                    self.original_post(settings.wenhao_base_url + path, {})
                req = self.http.call_args.args[0]
                self.assertEqual(req.get_header("X-service-key"), expected)
                self.assertNotIn("X-service-key", req.headers)
            with patch.object(settings, "wenhao_base_url", "http://not-local.invalid"):
                with self.assertRaises(ValueError):
                    self.original_post(settings.wenhao_base_url + "/api/wenhao/notify/send", {})

    def test_unauthorized_is_not_accepted_and_retries_after_key_fix(self):
        def request(url, body):
            if url.endswith("/audit/check"):
                return fixture.APPROVED
            if settings.wenhao_notify_key == "invalid":
                return self.original_post(url, body)
            if body["user_id"] == self.user.id:
                raise TimeoutError
            return fixture.SENT

        with patch.multiple(settings, mock_base_services=False, wenhao_notify_key="invalid",
                            wenhao_base_url="http://127.0.0.1:8004"):
            self.post.side_effect = request
            url = settings.wenhao_base_url + "/api/wenhao/notify/send"
            self.http.side_effect = HTTPError(url, 401, "Unauthorized", {}, None)
            first = self.ask("抑郁自杀")
            self.assertEqual(first["risk"]["handover"]["dispatch_status"], "not_accepted")
            self.assertFalse(first["risk"]["teacher_notified"])
            settings.wenhao_notify_key = "fixed"
            self.assertTrue(self.ask("抑郁自杀")["risk"]["teacher_notified"])
            self.assertEqual(len(self.rows(StudentHumanHandover)), 1)
            self.assertEqual([x.status for x in self.rows(StudentNotifyOutbox)
                              if x.user_id == self.user.id], ["unknown"])
            self.post.reset_mock()
            self.assertTrue(self.ask("抑郁自杀")["risk"]["teacher_notified"])
            self.post.assert_not_called()
