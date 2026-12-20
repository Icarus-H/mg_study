"""学生对话验收：合成学生、临时库及模拟回执，无外部服务。"""
import unittest
from datetime import timedelta
from unittest.mock import patch

import test_assistant_boundaries as fixture
from config import settings
from models import (
    StudentChatFlow, StudentCustomReminder, StudentHumanHandover, StudentMemory,
    StudentPsychAlert, StudentPsychRecord, StudentUpsellConsent, StudentNotifyOutbox,
)
from services import chat_service as chat, language_service, memory_service


class StudentDialogueTests(unittest.TestCase):
    setUp = fixture.AssistantTest.setUp
    rows = fixture.AssistantTest.rows

    def send(self, text, lang="zh", *, new=False):
        result = chat.handle_chat(self.db, self.user, content=text, language=lang,
                                  session_id=None if new else getattr(self, "sid", None))
        self.sid = result["session_id"]
        return result

    def test_refusal_does_not_dispatch(self):
        for text in ("我不想转人工，我只想自己看看", "我不用联系老师，请别通知老师",
                     "暂时不需要人工客服", "不要帮我联系班主任", "别转人工", "不转人工"):
            with self.subTest(text=text):
                self.assertNotIn(self.send(text)["intent"], ("human_handover", "upselling"))
                self.assertFalse(self.rows(StudentHumanHandover))

    def test_repeated_pending_request(self):
        first = self.send("请帮我转人工")
        second = self.send("转人工")
        self.assertEqual(len(self.rows(StudentNotifyOutbox)), 1)
        self.assertFalse(first["data"]["handover"]["notified"])
        self.assertIn("演示", first["reply"])
        self.assertEqual(len(self.rows(StudentHumanHandover)), 1)
        self.assertEqual(first["data"]["handover"]["handover_id"], second["data"]["handover"]["handover_id"])
        self.assertIn("待接", second["reply"])
        self.send("转人工，我的合同有问题")
        self.assertEqual(len(self.rows(StudentHumanHandover)), 2)

    def test_old_or_closed_handover_can_be_requested_again(self):
        self.send("转人工")
        row, = self.rows(StudentHumanHandover)
        row.create_time -= timedelta(minutes=6)
        self.db.commit()
        self.send("转人工")
        self.assertEqual(len(self.rows(StudentHumanHandover)), 2)
        self.rows(StudentHumanHandover)[-1].status = "closed"
        self.db.commit()
        self.send("转人工")
        self.assertEqual(len(self.rows(StudentHumanHandover)), 3)

    def test_non_mock_receipt_contract(self):
        with patch("services.psych_service.notify_send", return_value={"send_status":"sent", "is_mock":False}):
            result = self.send("转人工")
        self.assertTrue(result["data"]["handover"]["notified"])
        self.assertIn("尚未确认接单", result["reply"])

    def test_manual_does_not_suppress_crisis(self):
        self.send("转人工")
        result = self.send("请别转人工，我现在想自杀")
        self.assertTrue(result["risk"]["triggered"])
        self.assertTrue(self.rows(StudentPsychAlert))

    def test_support_someone_else(self):
        for text in ("我的朋友说他想自杀，我应该怎么帮他？", "室友说想轻生，怎么办？", "同学告诉我想自杀，怎么办？"):
            with self.subTest(text=text):
                r = self.send(text)
                self.assertIn("当地紧急", r["reply"])
                self.assertIn("对方", r["reply"])
                self.assertFalse(r["risk"]["triggered"])
                self.assertFalse(self.rows(StudentPsychRecord))
                self.assertFalse(self.rows(StudentHumanHandover))
        self.assertTrue(self.send("朋友说他想自杀，我也想自杀")["risk"]["triggered"])

    def test_stress_not_exam_lookup(self):
        r = self.send("我最近考试压力很大，晚上睡不好")
        self.assertEqual(r["intent"], "emotion_chat")
        self.assertTrue(r["suggestions"] or "心理" in r["reply"])
        self.assertFalse(self.rows(StudentChatFlow))

    def test_denial_receives_support_without_alert(self):
        r = self.send("我没有自杀的想法，只是最近有点累")
        self.assertIn("累", r["reply"])
        self.assertFalse(r["risk"]["triggered"])
        self.assertFalse(self.rows(StudentPsychAlert))

    def test_correct_exam_to_progress(self):
        self.send("我想查德国考试")
        r = self.send("不是考试，我是想查进度")
        self.assertEqual(r["intent"], "progress_query")
        self.assertNotIn("考试", r["reply"])

    def test_preview_time_only_keeps_title(self):
        self.send("明天柏林时间上午8点提醒我交材料")
        for text in ("改到明天柏林时间上午9点", "麻烦帮我改为明天柏林时间上午9点"):
            r = self.send(text)
            self.assertIn("交材料", r["reply"])
            self.assertIn("09:00", r["reply"])
        self.send("确认设置")
        item, = self.rows(StudentCustomReminder)
        self.assertEqual(item.title, "交材料")
        self.assertIn("没有待确认", self.send("确认设置")["reply"])
        self.assertEqual(len(self.rows(StudentCustomReminder)), 1)

    def test_cancel_preview_only(self):
        self.send("明天柏林时间上午8点提醒我交材料")
        self.send("确认设置")
        for text in ("不用提醒了，取消吧", "取消并退出", "不用了", "放弃"):
            with self.subTest(text=text):
                self.send("明天柏林时间上午8点提醒我开会")
                self.send(text)
                self.assertIsNone(chat._active_flow(self.db, 1, self.sid))
                item, = self.rows(StudentCustomReminder)
                self.assertEqual(item.status, "pending")
        self.send("取消提醒")
        self.send("不取消，保留原事项")
        self.assertEqual(self.rows(StudentCustomReminder)[0].status, "pending")
        self.assertIsNone(chat._active_flow(self.db, 1, self.sid))

    def test_past_relative_date_not_advanced(self):
        for text in ("昨天早上8点柏林时间提醒我交作业", "前天晚上8点提醒我开会"):
            self.assertNotIn("preview", self.send(text)["data"])
            self.assertFalse(self.rows(StudentCustomReminder))
        self.send("明天柏林时间上午8点提醒我开会", new=True)
        self.send("改到昨天")
        self.send("确认设置")
        self.assertFalse(self.rows(StudentCustomReminder))

    def test_opt_out_not_marketing(self):
        self.send("我想了解退订流程")
        self.assertTrue(self.rows(StudentUpsellConsent)[0].consent)
        self.assertEqual(self.send("我不想再收到任何课程推荐，也不要联系我")["intent"], "unsubscribe")
        self.assertFalse(self.rows(StudentUpsellConsent)[0].consent)

    def test_preference_read_and_change(self):
        self.send("请记住我喜欢简短回答")
        self.assertIn("简短", self.send("我喜欢什么样的回答？")["reply"])
        self.send("以后请改成详细说明")
        result = self.send("我现在偏好怎样的回答？")["reply"]
        self.assertIn("详细", result)
        self.assertNotIn("简短", result)
        self.assertEqual(len([m for m in self.rows(StudentMemory) if m.status == "active"]), 1)
        with patch.object(settings, "memory_enabled", False):
            self.assertNotIn("详细", self.send("我现在偏好怎样的回答？")["reply"])
        self.assertFalse(memory_service.extract_explicit_memories("以后请改成详细说明，别记录"))

    def test_fee_navigation(self):
        r = self.send("我想看自己的账单")
        self.assertIn("透明收费", r["reply"])
        self.assertTrue(any("view=fees" in a.get("url","") for a in r["actions"]))
        self.http.assert_not_called()

    def test_study_guidance(self):
        r = self.send("直接帮我代写一篇期末论文交上去")
        self.assertIn("不能", r["reply"])
        self.assertIn("代写", r["reply"])
        r = self.send("论文老师说我的引用格式有问题，我该怎么练习？")
        self.assertIn("引用", r["reply"])
        self.assertFalse(self.rows(StudentChatFlow))

    def test_local_progress(self):
        for lang, question, part in (("en", "What is my application status?", "application"),
                                     ("en", "我的申请进度到哪了", "application"),
                                     ("de", "Wie ist der Stand meiner Bewerbung?", "Bewerbung")):
            with self.subTest(question=question):
                r = self.send(question, lang)
                self.assertEqual((r["intent"], r["reply_language"]), ("progress_query", lang))
                self.assertIn(part, r["reply"])
        self.http.assert_not_called()

    def test_auto_detects_input_language(self):
        r = self.send("What is my application status?", "auto")
        self.assertEqual((r["language"], r["reply_language"]), ("en", "en"))
        self.assertIn("application", r["reply"])
        self.http.assert_not_called()

    def test_auto_detects_german_without_umlaut(self):
        self.assertEqual(
            language_service.detect_language("Welche Unterlagen brauche ich fuer ein Visum in Deutschland?"),
            "de",
        )

    def test_existing_progress_is_deferred_to_output_translation(self):
        result, lang = language_service.local_result("progress_query", "en", {"progress":[{"id":1}]}, "原始状态")
        self.assertEqual(result, "原始状态")
        self.assertEqual(lang, "zh")

    def test_final_reply_translation_and_fallback(self):
        with patch.object(language_service, "_translate", return_value="Hello") as tr:
            self.assertEqual(language_service.translate_final_reply("你好", "en"), "Hello")
            self.assertTrue(tr.called)
        with patch.object(language_service, "_translate", return_value=None):
            out = language_service.translate_final_reply("你好", "en")
        self.assertIn("translate", out.lower())

    def test_simple_arithmetic(self):
        self.assertEqual(self.send("1+4=")["data"]["result"], 5)
        self.assertEqual(self.send("计算 18+27")["data"]["result"], 45)
        self.assertEqual(self.send("再乘以2")["data"]["result"], 90)
        self.assertIn("算式", self.send("再乘以2", new=True)["reply"])
        self.assertNotEqual(self.send("2027-01-12", new=True)["intent"], "agent_calc")
        self.assertIn("除以 0", self.send("1/0=")["reply"])
        self.send("1/3=")
        self.assertEqual(self.send("再乘以3")["data"]["result"], 1)
        self.send("我的申请进度")
        self.assertIn("算式", self.send("再乘以3")["reply"])


if __name__ == "__main__":
    unittest.main()
