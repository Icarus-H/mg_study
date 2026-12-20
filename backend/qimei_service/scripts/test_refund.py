"""合成退费、多轮确认、业务转接和跟进。无真实服务调用。"""
import unittest
from datetime import timedelta
from unittest.mock import patch

import test_assistant_boundaries as base
import test_service_receipts as fixture
from config import settings
from deps import AuthUser
from exceptions import ApiError
from models import (StudentChatMessage, StudentHighRiskAlert, StudentHumanHandover,
                    StudentNotifyOutbox, StudentPsychAlert, StudentTeamMember, SysUser)
from services import chat_service as chat, psych_service as psych, risk_service as risk


class Refund(unittest.TestCase):
    rows = base.AssistantTest.rows

    def setUp(self):
        base.AssistantTest.setUp(self)
        self.db.add(SysUser(id=21, username="advisor", user_type="employee", real_name="Advisor", status="normal"))
        self.db.add(StudentTeamMember(student_id=1, user_id=21, team_role="main_consultant", status="active"))
        self.db.commit()
        self.owner = AuthUser(21, "owner", "Owner", "employee", "sales", "sales")
        self.other = AuthUser(14, "other", "Other", "employee", "teacher", "teacher")

    def send(self, text, fresh=False):
        r = chat.handle_chat(self.db, self.user, content=text, language="zh",
                             session_id=None if fresh else getattr(self, "sid", None))
        self.sid = r["session_id"]
        return r

    def test_high_and_duplicate(self):
        for text in ("退费", "退款！", "帮我退费", "我想退费怎么办", "我需要退费", "我要退款，现在就办。", "退费，转人工"):
            with self.subTest(text=text):
                r = self.send(text)
                self.assertTrue(r["risk"]["triggered"])
                self.assertIn("refund", r["risk"]["business_types"])
                self.assertEqual(r["risk"]["handover"]["target_role"], "consultant")
                self.assertFalse(r["risk"]["teacher_notified"])
                self.assertIn("演示", r["reply"])
        self.assertIn("refund", self.send("确定")["risk"]["business_types"])
        self.assertEqual(len(self.rows(StudentHighRiskAlert)), 1)
        self.assertEqual(len(self.rows(StudentHumanHandover)), 1)
        self.assertEqual([n.user_id for n in self.rows(StudentNotifyOutbox)], [21])
        self.assertFalse(self.rows(StudentPsychAlert))

    def test_inquiry_and_confirmation(self):
        for text in ("可以退费吗", "退费需要满足什么条件？", "我能申请退款吗", "怎么退费", "我下个月才到期，现在申请退费来得及吗？"):
            with self.subTest(text=text):
                r = self.send(text)
                self.assertFalse(r["risk"]["triggered"])
                self.assertEqual(r["risk"]["refund_level"], "medium")
                self.assertIn("顾问", r["reply"])
        self.assertFalse(self.rows(StudentHumanHandover))
        self.assertIn("refund", self.send("是的")["risk"]["business_types"])

    def test_no_false_alert(self):
        for text in ("退费政策是什么", "我不想退费", "我不是要退费，只是了解规则。", "朋友说他要退款",
                     "同学问我怎么退费", "我想了解退款政策", "退费流程是什么", "我想退费，但先不用了",
                     "帮我妈申请退费", "退款到账了吗", "退费，不要转人工"):
            with self.subTest(text=text):
                self.assertFalse(self.send(text, fresh=True)["risk"]["triggered"])
        self.assertFalse(self.rows(StudentHumanHandover))

    def test_scope_and_expiry(self):
        for change in ("fresh", "stale", "topic", "decline", "disabled"):
            self.send("可以退费吗", fresh=True)
            if change == "stale":
                for row in self.rows(StudentChatMessage):
                    row.create_time -= timedelta(hours=1)
                self.db.commit()
            if change == "topic":
                self.send("你好")
            if change == "decline":
                self.send("不用了")
            with patch.object(settings, "memory_enabled", change != "disabled"):
                self.assertFalse(self.send("确定", fresh=change == "fresh")["risk"]["triggered"])
        self.assertFalse(self.rows(StudentHighRiskAlert))

    def test_ambiguous_and_reversed_language(self):
        from services import refund_service as refund
        for text in ("能不能退费", "可以退款吗", "退费申请有什么条件", "我想知道能不能退款", "我要退费需要什么条件"):
            with self.subTest(text=text):
                self.assertEqual(refund.level(text), "medium")
        for text in ("别联系我，我要退费", "我只是问问，退费", "之前我想退费，现在不需要了",
                     "我已经申请退款了", "如果我想退费，怎么处理", "客服说可以退费", "帮别人申请退款"):
            with self.subTest(text=text):
                self.assertNotEqual(refund.level(text), "high")
        self.assertEqual([r["risk_type"] for r in psych.detect_business_risks("我要退学费")], ["refund"])
        self.assertEqual(refund.level("我不想退费了，但现在我确定要退款"), "high")

    def test_dify_does_not_route_refund_to_complaint_extraction(self):
        self.assertEqual(chat.classify_intent("我要投诉，退费"), "business_support")
        self.assertEqual(chat.classify_intent("我要投诉老师态度差"), "feedback_submit")

    def test_medium_private_and_confirmation_cannot_reopen_closed(self):
        self.send("退费需要什么条件")
        self.assertFalse(chat.memory_service.get_recent_turns(self.db, self.sid))
        self.send("确定")
        row, = self.rows(StudentHumanHandover)
        alert, = self.rows(StudentHighRiskAlert)
        psych.close_handover(self.db, self.owner, row.id, status="accepted")
        risk.follow_business_alert(self.db, self.owner, alert.id, status="resolved", follow_record="已回访")
        self.assertFalse(self.send("是的")["risk"]["triggered"])
        self.assertEqual(len(self.rows(StudentHumanHandover)), 1)

    def test_teacher_fallback_and_crisis_priority(self):
        self.db.get(SysUser, 21).status = "disabled"
        self.db.commit()
        self.assertEqual(self.send("退款")["risk"]["handover"]["target_role"], "teacher")
        self.db.get(SysUser, 21).status = "normal"
        self.db.commit()
        r = self.send("我要退费，我想自杀")
        self.assertEqual(r["risk"]["handover"]["target_role"], "teacher")
        self.assertEqual(len(self.rows(StudentPsychAlert)), 1)

    def test_reason_keeps_confirmation_and_emergency_wins(self):
        self.send("可以退费吗")
        r = self.send("因为课程时间不合适")
        self.assertIn("确定", r["reply"])
        self.assertFalse(r["risk"]["triggered"])
        self.assertTrue(self.send("确定")["risk"]["triggered"])
        self.assertEqual(len(self.rows(StudentHumanHandover)), 1)
        self.assertNotIn("课程时间", self.rows(StudentHumanHandover)[0].reason)
        self.assertEqual(self.send("我遇到危险，需要急救，也想退款")["intent"], "emergency")

    def test_no_role_expansion_and_no_stale_open(self):
        alert = StudentHighRiskAlert(student_id=1, risk_type="dropout", status="pending",
                                    source="chat", trigger_reason="test")
        self.db.add(alert)
        self.db.commit()
        with self.assertRaises(ApiError):
            risk.follow_business_alert(self.db, self.owner, alert.id, status="resolved", follow_record="not owner")
        self.assertEqual(alert.status, "pending")
        self.send("退费需要什么条件")
        self.send("帮我查申请进度")
        self.assertFalse(self.send("确定")["risk"]["triggered"])

    def test_receipt_and_follow(self):
        with patch.object(settings, "mock_base_services", False):
            self.post.side_effect = [fixture.APPROVED, fixture.APPROVED, fixture.SENT,
                                     fixture.ok(send_status="sent", log_id=9, retry_count=0)]
            a = self.send("退费")
            self.assertTrue(a["risk"]["teacher_notified"])
            body = self.post.call_args_list[2].args[1]
            self.assertEqual(body["priority"], "high")
            self.assertNotEqual(body["notification_type"], "psych_alert")
            self.assertEqual(body["user_id"], 21)
            self.assertTrue(self.send("退款")["risk"]["teacher_notified"])
            self.assertEqual(self.post.call_count, 4)
        alert, = self.rows(StudentHighRiskAlert)
        row, = self.rows(StudentHumanHandover)
        with self.assertRaises(ApiError):
            risk.follow_business_alert(self.db, self.other, alert.id, follow_record="越权", status="resolved")
        with self.assertRaises(ApiError):
            risk.follow_business_alert(self.db, self.owner, alert.id, follow_record="跳过接单", status="resolved")
        psych.close_handover(self.db, self.owner, row.id, status="accepted")
        self.assertIn("已接单", self.send("退费")["reply"])
        with self.assertRaises(ApiError):
            psych.close_handover(self.db, self.owner, row.id, status="closed")
        risk.follow_business_alert(self.db, self.owner, alert.id, follow_record="已联系", status="following")
        self.send("退费")
        self.assertEqual(len(self.rows(StudentHumanHandover)), 1)
        risk.follow_business_alert(self.db, self.owner, alert.id, follow_record="已回访", status="resolved")
        self.assertEqual(row.status, "closed")
        self.assertTrue(row.closed_at)
        self.send("退款")
        self.assertEqual(len(self.rows(StudentHumanHandover)), 2)

    def test_audit_failure_and_unknown(self):
        with patch.object(settings, "mock_base_services", False):
            self.post.side_effect = [fixture.APPROVED, TimeoutError()]
            r = self.send("退费")
            self.assertEqual(r["data"]["reason"], "audit_unavailable")
            self.assertFalse(r["risk"]["teacher_notified"])
            self.assertFalse(self.rows(StudentHighRiskAlert))
            self.post.side_effect = [fixture.APPROVED, fixture.APPROVED, TimeoutError()]
            for _ in range(2):
                r = self.send("退款", fresh=True)
                self.assertFalse(r["risk"]["teacher_notified"])
                self.assertEqual(r["risk"]["handover"]["dispatch_status"], "unknown")
            self.assertEqual(self.post.call_count, 5)

    def test_center_accepted_is_not_delivery(self):
        with patch.object(settings, "mock_base_services", False):
            self.post.side_effect = [fixture.APPROVED, fixture.APPROVED,
                                     fixture.ok(send_status="accepted", log_id=34, retry_count=0)]
            for _ in range(2):
                r = self.send("退费")
                self.assertFalse(r["risk"]["teacher_notified"])
                self.assertEqual(r["risk"]["handover"]["dispatch_status"], "accepted")
                self.assertIn("已受理", r["reply"])
            self.assertEqual(self.post.call_count, 3)

    def test_denial_never_becomes_a_followup(self):
        self.send("能退款吗")
        self.send("不要转人工，因为太贵")
        self.assertFalse(self.send("是的")["risk"]["triggered"])
        self.assertFalse(self.rows(StudentHumanHandover))

    def test_application_owner_before_teacher(self):
        from models import ApplicationProgress
        self.rows(StudentTeamMember)[0].status = "inactive"
        self.db.add(ApplicationProgress(student_id=1, stage="test", handler_id=21))
        self.db.commit()
        self.assertEqual(self.send("退款")["risk"]["handover"]["target_role"], "consultant")


if __name__ == "__main__":
    unittest.main()
