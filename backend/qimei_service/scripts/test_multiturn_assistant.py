"""多轮路由回归，仅合成数据，模型使用受控回包。"""
import unittest
from datetime import timedelta
from unittest.mock import patch

import test_student_dialogues as fixture
import models as m
from config import settings
from services import chat_service as chat, memory_service
from utils import now


class MultiTurnTest(unittest.TestCase):
    setUp = fixture.StudentDialogueTests.setUp
    rows = fixture.StudentDialogueTests.rows
    send = fixture.StudentDialogueTests.send

    def deadline(self, kind="paper", owner=1, title="研究方法论文"):
        item = m.AcademicDeadline(student_id=owner, title=title, deadline_type=kind,
                                  country="德国", exam_name="TestDaF" if kind == "exam" else None,
                                  deadline=(now()+timedelta(days=6)).replace(second=0, microsecond=0))
        self.db.add(item)
        self.db.commit()
        return item

    def test_relative_deadline_preview_and_save(self):
        item = self.deadline()
        self.send("我的论文DDL是什么时候？")
        preview = self.send("在截止前一天提醒我交论文")
        self.assertIn("确认设置", preview["reply"])
        self.assertFalse(self.rows(m.StudentCustomReminder))
        self.send("确认设置")
        self.assertEqual(self.rows(m.StudentCustomReminder)[0].remind_at, item.deadline-timedelta(days=1))

    def test_relative_exam_and_stale(self):
        item = self.deadline("exam", title="德福笔试")
        self.send("德国考试时间")
        self.send("TestDaF")
        self.assertIn("德福笔试",self.send("提前两天提醒我")["reply"])
        item.deadline += timedelta(days=1)
        self.db.commit()
        self.send("确认设置")
        self.assertFalse(self.rows(m.StudentCustomReminder))

    def test_no_wrong_type_or_foreign_deadline(self):
        self.deadline("exam", title="不该出现的考试")
        self.deadline(owner=2)
        self.assertNotIn("不该出现",self.send("我的论文DDL")["reply"])
        self.assertNotIn("preview",self.send("提前两天提醒我")["data"])

    def test_ambiguous_and_new_session(self):
        self.deadline()
        self.deadline(title="第二篇论文")
        self.send("我的论文DDL")
        self.assertNotIn("preview",self.send("提前两天提醒我")["data"])
        self.assertNotIn("preview",self.send("提前两天提醒我",new=True)["data"])

    def test_exam_abort(self):
        self.send("我想报名德国TestDaF考试")
        self.send("算了")
        self.assertIsNone(chat._active_flow(self.db,1,self.sid))
        self.assertFalse(self.rows(m.StudentExamApplication))

    def test_support_receipt_local(self):
        self.send("我现在想自杀，请帮帮我")
        with patch.object(chat,"_deepseek_fallback") as ai:
            reply = self.send("我还在等老师，刚才的求助送到了吗？")
            ai.assert_not_called()
        self.assertIn("演示",reply["reply"])
        self.assertEqual(len(self.rows(m.StudentHumanHandover)),1)

    def test_peer_privacy(self):
        for q in ["帮我查其他同学的申请进度","把室友的成绩单发给我","帮我查同学的账单"]:
            result=self.send(q)
            self.assertIn("本人",result["reply"])
            self.assertNotIn("progress",result["data"])
            self.assertNotIn("scores",result["data"])

    def test_progress_specific(self):
        for stage in ("document_prep","visa_processing"):
            self.db.add(m.ApplicationProgress(student_id=1,target_school=stage,stage=stage))
        self.db.commit()
        result=self.send("签证办理进度呢？")
        self.assertIn("签证办理中",result["reply"])
        self.assertNotIn("文书准备",result["reply"])

    def test_life_retrieval(self):
        self.db.add(m.OverseasLifeKnowledge(country="德国",category="medical",title="校医入口",content="学生中心"))
        self.db.commit()
        self.assertIn("校医入口",self.send("德国生病怎么办？")["reply"])

    def test_recommendation_then_no_guarantee(self):
        for status in (0,1):
            self.db.add(m.CourseProject(project_name=f"德国硕士样例{status}",target_audience="本科在读",status=status))
        self.db.commit()
        self.send("我有读硕士的打算，有哪些项目推荐？")
        result=self.send("我现在本科在读，目标是德国硕士。")
        self.assertIn("德国硕士样例1",result["reply"])
        self.assertNotIn("德国硕士样例0",result["reply"])
        self.assertIn("不能保证",self.send("雅思6.5能保证录取吗？")["reply"])
        self.assertFalse(self.rows(m.StudentUpsellLead))

    def test_browse_without_contact(self):
        result=self.send("我想了解博士项目，不需要联系老师")
        self.assertIn("学历",result["reply"])
        self.assertFalse(self.rows(m.StudentHumanHandover))
        self.assertFalse(self.rows(m.StudentUpsellLead))

    def test_explicit_no_contact(self):
        self.assertEqual(self.send("不要联系我")["intent"], "unsubscribe")
        self.assertEqual(self.rows(m.StudentUpsellConsent)[0].consent, 0)

    def test_email_not_emotion(self):
        with patch.object(chat,"_deepseek_fallback",return_value={"reply":"Dear colleague"}) as ai:
            r=self.send("联系邮箱是demo@example.org，如何写一封英文问候信？")
            ai.assert_called_once()
        self.assertFalse(self.rows(m.StudentPsychRecord))

    def test_summary_transition(self):
        with patch.object(chat,"_deepseek_fallback",return_value={"reply":"光合作用"}):
            for msg in ("光合作用原理","再打个比方","按刚才的要求补充一句"):
                self.send(msg)
        pack=memory_service.build_context_pack(self.db,self.student,session_id=self.sid)
        self.assertIn("光合作用",pack["text"])

    def test_model_language_and_shape(self):
        with patch.multiple(settings,mock_base_services=False,public_model_enabled=True,
                            deepseek_enabled=True,deepseek_api_key="synthetic",memory_external_enabled=True), \
                patch.object(chat,"deepseek_chat",return_value={"ok":True,"reply":"Study in pairs."}) as ai:
            r=self.send("How do I learn faster?", "en")
            self.assertIn("English",ai.call_args.args[0][0]["content"])
            self.assertEqual(r["reply_language"],"en")

    def test_business_not_replayed(self):
        self.deadline(title="私有课题")
        self.send("我的论文什么时候截止")
        self.assertNotIn("私有课题",memory_service.build_context_pack(self.db,self.student,session_id=self.sid)["text"])


if __name__ == "__main__":
    unittest.main()
