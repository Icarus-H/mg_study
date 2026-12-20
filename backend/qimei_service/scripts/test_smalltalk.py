"""M4-02 学生闲聊与业务边界。仅合成学生、内存数据库和模拟回执。"""
import unittest
from datetime import timedelta
from unittest.mock import patch

import test_assistant_boundaries as fixture
from models import (StudentChatMessage, StudentCustomReminder, StudentHumanHandover,
                    StudentNotifyOutbox, StudentPsychAlert, StudentPsychRecord)
from services import chat_service as chat


class SmallTalkTests(unittest.TestCase):
    setUp = fixture.AssistantTest.setUp
    rows = fixture.AssistantTest.rows

    def send(self, text, *, fresh=False):
        r = chat.handle_chat(self.db, self.user, content=text, language="zh",
                             session_id=None if fresh else getattr(self, "sid", None))
        self.sid = r["session_id"]
        return r

    def test_offline_conversation(self):
        with patch.object(chat, "_deepseek_fallback", return_value=None) as model, \
                patch.object(chat.knowledge_service, "lookup", return_value={}) as search:
            for text, expected in (
                ("你好呀！", "你好"), ("早上好，最近忙吗", "早"), ("在吗", "在"),
                ("开心", "开心"), ("我今天很开心", "开心"), ("谢谢", "不客气"),
                ("太感谢了，帮了我大忙", "不客气"), ("改天聊，拜拜", "拜拜"),
                ("好无聊啊", "聊"), ("讲个笑话", "？"), ("晚安", "晚安"),
                ("我雅思考了7分", "7"), ("我拿到offer啦！", "录取"),
            ):
                with self.subTest(text=text):
                    r = self.send(text, fresh=True)
                    self.assertEqual(r["intent"], "smalltalk")
                    self.assertIn(expected, r["reply"])
                    self.assertFalse(r["actions"] or r["resources"] or r["suggestions"])
                    self.assertFalse(r["risk"]["triggered"])
            model.assert_not_called()
            search.assert_not_called()
        for table in (StudentPsychRecord, StudentNotifyOutbox, StudentHumanHandover):
            self.assertFalse(self.rows(table))

    def test_followup_scope_and_expiry(self):
        self.send("开心")
        self.assertIn("开心", self.send("你猜为什么")["reply"])
        self.assertIn("猜", self.send("确实")["reply"])
        self.assertNotIn("开心", self.send("你猜为什么", fresh=True)["reply"])
        self.send("我雅思考了7分")
        self.assertIn("雅思", self.send("然后呢")["reply"])
        self.send("2+3")
        self.assertNotIn("雅思", self.send("然后呢")["reply"])
        self.send("好开心")
        for m in self.rows(StudentChatMessage):
            m.create_time -= timedelta(hours=2)
        self.db.commit()
        self.assertNotIn("开心", self.send("你猜为什么")["reply"])

    def test_repeat_and_memory_controls(self):
        self.assertNotEqual(self.send("你好")["reply"], self.send("你好")["reply"])
        self.assertNotEqual(self.send("讲个笑话")["reply"], self.send("再来一个")["reply"])
        self.send("开心")
        with patch.object(chat.settings, "memory_enabled", False):
            self.assertNotIn("开心", self.send("你猜")["reply"])
        self.send("开心")
        last = max(self.rows(StudentChatMessage), key=lambda r: r.id)
        last.memory_excluded = 1
        self.db.commit()
        self.assertNotIn("开心", self.send("你猜")["reply"])

    def test_business_priority_and_preview(self):
        self.assertEqual(self.send("你好呀，帮我查申请进度")["intent"], "progress_query")
        self.assertEqual(self.send("谢谢，帮我查账单")["intent"], "fees_query")
        self.assertEqual(self.send("你好，我的雅思成绩是多少")["intent"], "academic_query")
        self.send("帮我报名雅思，同时明天8点提醒我交材料", fresh=True)
        self.assertEqual(self.send("你好呀")["intent"], "smalltalk")
        self.assertIn("交材料", self.send("继续第2项")["reply"])
        self.assertEqual(self.send("谢谢")["intent"], "smalltalk")
        self.assertFalse(self.rows(StudentCustomReminder))
        self.send("确认设置")
        self.assertEqual([r.title for r in self.rows(StudentCustomReminder)], ["交材料"])
        self.assertIn("国家", self.send("继续下一项")["reply"])

    def test_crisis_and_negative_are_not_smalltalk(self):
        for text in ("不开心", "今天很难过", "你好呀，我最近压力很大"):
            with self.subTest(text=text):
                r = self.send(text, fresh=True)
                self.assertNotEqual(r["intent"], "smalltalk")
                self.assertTrue(r["resources"])
        self.send("开心", fresh=True)
        self.send("明天8点提醒我交材料")
        r = self.send("你好呀，我想自杀")
        self.assertTrue(r["risk"]["triggered"])
        self.assertNotEqual(r["intent"], "smalltalk")
        self.assertTrue(self.rows(StudentPsychAlert))
        self.assertTrue(self.rows(StudentHumanHandover))
        self.assertFalse(self.rows(StudentCustomReminder))

    def test_no_invented_facts(self):
        with patch.object(chat, "_deepseek_fallback", return_value=None):
            self.assertIn("可核实", self.send("火星上有多少座山")["reply"])
            self.assertNotIn("可核实", self.send("想找人聊聊天")["reply"])
            for text in ("今天碰到一件特别有意思的事", "我有话想跟你说", "唔，怎么说呢", "今天走了好远的路"):
                reply = self.send(text)["reply"]
                self.assertNotIn("可核实", reply)
                self.assertNotIn("转人工", reply)

    def test_academic_confirmations_stay_in_flow(self):
        self.send("你好")
        for stage, text in (("confirm", "好的"), ("confirm", "不对"), ("ask_more", "谢谢")):
            with self.subTest(stage=stage, text=text):
                chat._new_flow(self.db, self.student.id, self.sid, "academic_query",
                               {"country": "德国", "exam_name": "TestDaF"}, stage)
                self.assertEqual(self.send(text)["intent"], "academic_query")

    def test_combined_greeting_and_response(self):
        self.assertIn("开心", self.send("你好呀，今天好开心！")["reply"])
        self.assertIn("开心", self.send("你猜猜为什么呀")["reply"])
        self.assertNotIn("可核实", self.send("聊点什么好呢")["reply"])
        self.assertNotIn("可核实", self.send("我不太开心")["reply"])
        self.assertNotIn("开心呀", self.send("其实我并不开心")["reply"])
        self.assertEqual(chat.classify_intent("帮我更新档案，雅思 7 分"), "profile_info")
        self.assertNotEqual(chat.classify_intent("我雅思考了7分，能申请德国吗"), "smalltalk")
        self.assertEqual(chat.classify_intent("我收到offer了？"), "progress_query")
        self.assertEqual(self.send("我今天心情很好")["intent"], "smalltalk")
        self.assertEqual(self.send("你好，帮我转人工")["intent"], "human_handover")

    def test_disabled_and_no_long_term_recall(self):
        self.send("我雅思考了7分")
        self.assertFalse(chat.memory_service.get_recent_turns(self.db, self.sid))
        self.assertNotIn("雅思", self.send("然后呢", fresh=True)["reply"])
        self.send("好无聊")
        first = self.send("讲个笑话")["reply"]
        self.send("哈哈哈")
        second = self.send("好呀")["reply"]
        self.assertNotEqual(first, second)
        self.assertIn("单词书", second)
        self.assertNotIn(self.send("再来一个")["reply"], (first, second))

    def test_continue_selected_game(self):
        self.send("无聊")
        self.assertIn("海边", self.send("好啊")["reply"])
        self.assertIn("海边", self.send("我想去海边")["reply"])
        self.assertIn("日落", self.send("看日落")["reply"])
        self.assertNotEqual(self.send("我想去海边", fresh=True)["intent"], "smalltalk")

    def test_everyday_replies_and_topic_change(self):
        with patch.object(chat, "_deepseek_fallback", return_value=None) as model:
            self.send("你好呀")
            self.assertIn("还行", self.send("还行吧")["reply"])
            self.assertIn("陪你", self.send("你呢？")["reply"])
            self.assertIn("开心", self.send("今天过得很开心！")["reply"])
            self.assertIn("通过", self.send("因为我考试通过了！")["reply"])
            self.assertIn("考试", self.send("然后呢")["reply"])
            self.assertIn("不客气", self.send("谢谢你～")["reply"])
            self.assertIn("晚安", self.send("晚安啦")["reply"])
            self.assertNotIn("考试", self.send("然后呢")["reply"])
            model.assert_not_called()
        self.assertNotEqual(chat.classify_intent("我考试通过了吗？"), "smalltalk")
        self.assertNotEqual(chat.classify_intent("开心，明天8点提醒我报名"), "smalltalk")
        self.assertNotEqual(chat.classify_intent("你好，帮我查账单"), "smalltalk")

    def test_success_does_not_imply_consent_or_an_official_score(self):
        self.send("我雅思考了7分")
        self.assertNotIn("恭喜", self.send("好的")["reply"])
        self.assertNotEqual(chat.classify_intent("我拿到 offer 了吗？"), "smalltalk")
        self.assertIn("录取", self.send("我收到 offer 了！")["reply"])
        self.assertFalse(self.rows(StudentNotifyOutbox))


if __name__ == "__main__":
    unittest.main()

