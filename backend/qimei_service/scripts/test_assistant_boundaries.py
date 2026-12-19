"""仅合成数据，外部传输替换为断言。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_service_receipts as fixture
import clients
from config import settings
from exceptions import ApiError
from deps import AuthUser
from models import (SysUser, StudentPsychRecord, StudentPsychProfile, StudentHighRiskAlert,
                    StudentPsychAlert, StudentNotifyOutbox, StudentHumanHandover)
from services import chat_service as chat, psych_service as psych, language_service as language, life_service, agent_tools_service


class AssistantTest(unittest.TestCase):
    def setUp(self):
        fixture.ReceiptTest.setUp(self)
        self.db.add(SysUser(id=14, username="emp", user_type="employee", real_name="Assigned"))
        self.db.commit()
        for ctx in (patch.multiple(settings, mock_base_services=True, translation_enabled=True,
                                    deepseek_enabled=True), patch("urllib.request.urlopen", side_effect=OSError())):
            self.http = ctx.start()
            self.addCleanup(ctx.stop)

    def ask(self, text):
        return chat.handle_chat(self.db, self.user, content=text, language="zh")

    def rows(self, cls):
        return list(self.db.scalars(select(cls)))

    def test_no_external_network_in_mock(self):
        language.normalize_input("my personal billing information", "en")
        language.format_reply("个人账单", "en")
        life_service.resolve_ip_country("8.8.8.8")
        agent_tools_service.handle(self.db, self.student, "柏林天气", "weather")
        with patch.object(settings, "deepseek_api_key", "synthetic"):
            clients.deepseek_chat([{"role": "user", "content": "什么是光合作用"}])
        self.http.assert_not_called()

    def test_prompt_not_logged(self):
        with self.assertLogs("qimei.clients", level="WARNING") as logs:
            clients.llm_invoke("emotion_chat", "PRIVATE-MARKER")
        self.assertNotIn("PRIVATE-MARKER", str(logs.output))

    def test_business_questions_not_personal_risk(self):
        for text in ["请问退费流程是什么？", "我不想退费", "同学问我怎么退费", "我想了解退款政策"]:
            self.assertFalse(psych.detect_business_risks(text))
            reply = self.ask(text)
            self.assertFalse(reply["risk"]["triggered"])
        self.assertFalse(self.rows(StudentPsychRecord))
        self.assertFalse(self.rows(StudentHighRiskAlert))

    def test_business_escalation_not_mental(self):
        res = self.ask("我确定要申请退费")
        self.assertTrue(res["risk"]["triggered"])
        self.assertFalse(self.rows(StudentPsychAlert))
        self.assertEqual(len(self.rows(StudentHighRiskAlert)), 1)
        self.assertNotIn("心理", res["reply"])
        self.assertNotIn("high", [p.risk_level for p in self.rows(StudentPsychProfile)])

    def test_mixed_urgent_uses_explicit_location(self):
        self.student.abroad_country = "德国"
        res = self.ask("我现在在新加坡，我想自杀，也想申请退费")
        self.assertIn("995", res["reply"])
        self.assertNotIn("12356", res["reply"])
        self.assertEqual(len(self.rows(StudentPsychAlert)), 1)
        self.assertFalse(any("优惠" in x.content for x in self.rows(StudentNotifyOutbox)))

    def test_unknown_region_does_not_guess(self):
        self.student.abroad_country = "德国"
        reply = self.ask("我需要紧急急救电话")
        self.assertIn("所在地", reply["reply"])
        self.assertNotIn("112", str(reply))
        self.assertFalse(self.rows(StudentPsychRecord))

    def test_tool_does_not_write_care(self):
        self.ask("计算 18+27")
        self.assertFalse(self.rows(StudentPsychRecord))
        self.ask("我今天很焦虑")
        self.assertTrue(self.rows(StudentPsychRecord))
        data = psych.student_psych_overview(self.db, 1)
        for field in ("emotion_score", "keywords", "risk_level", "weekly_summary"):
            self.assertNotIn(field, str(data))

    def test_receipt_does_not_accept_and_only_target_can_act(self):
        self.ask("请转人工，私密标记")
        row, = self.rows(StudentHumanHandover)
        self.assertEqual(row.status, "pending")
        self.assertIsNone(row.accepted_at)
        notification, = self.rows(StudentNotifyOutbox)
        self.assertNotIn("私密标记", notification.content)
        other = AuthUser(15, "staff", "other", "employee", "sales", "sales")
        owner = AuthUser(14, "staff", "owner", "employee", "sales", "sales")
        self.assertFalse(psych.list_handovers(self.db, other))
        with self.assertRaises(ApiError):
            psych.close_handover(self.db, other, row.id, status="accepted")
        self.assertEqual(psych.close_handover(self.db, owner, row.id, status="accepted")["status"], "accepted")
        self.assertIsNotNone(row.accepted_at)
        psych.close_handover(self.db, owner, row.id)
        with self.assertRaises(ApiError):
            psych.close_handover(self.db, owner, row.id, status="accepted")

    def test_handover_rejects_student_as_contact(self):
        self.db.add(SysUser(id=21, username="peer", real_name="peer", user_type="student"))
        self.student.class_teacher_id = 21
        self.db.commit()
        self.ask("转人工")
        row, = self.rows(StudentHumanHandover)
        self.assertIsNone(row.handover_user_id)
        self.assertFalse(self.rows(StudentNotifyOutbox))

    def test_student_handover_tracking_after_reload(self):
        self.ask("转人工，私密详情")
        row, = self.rows(StudentHumanHandover)
        notice, = self.rows(StudentNotifyOutbox)
        owner = AuthUser(14,"worker","owner","employee","sales","sales")

        def read():
            self.db.expire_all()
            return psych.my_handovers(self.db, self.user)[0]

        first = read()
        self.assertEqual((first["status"],first["dispatch_status"]),("pending","sent"))
        self.assertTrue(first["is_mock"])
        self.assertNotIn("私密详情",str(first))
        self.assertNotIn("handover_user_id", first)
        notice.status = "unknown"
        self.db.commit()
        self.assertEqual(read()["dispatch_status"],"unknown")
        notice.status = "failed"
        self.db.commit()
        self.assertEqual(read()["dispatch_status"],"failed")
        psych.close_handover(self.db,owner,row.id,status="accepted")
        self.assertTrue(read()["accepted_at"])
        self.assertEqual(read()["status"],"accepted")
        psych.close_handover(self.db,owner,row.id)
        self.assertTrue(read()["closed_at"])
        self.assertEqual(read()["status"],"closed")
        with self.assertRaises(ApiError):
            psych.my_handovers(self.db,owner)
        row.source_type = "psych_crisis"
        self.db.commit()
        self.assertFalse(psych.my_handovers(self.db,self.user))

    def test_handover_unassigned(self):
        with patch.object(psych, "resolve_handover_target", return_value=(None, None)):
            result = self.ask("转人工")
        self.assertEqual(result["data"]["handover"]["dispatch_status"], "unassigned")
        self.assertEqual(psych.my_handovers(self.db,self.user)[0]["dispatch_status"],"unassigned")
        self.assertFalse(result["risk"]["teacher_notified"])

    def test_read_policy_is_not_consent(self):
        from models import StudentLifeInterest, StudentUpsellLead
        life_service.trigger_policy_push(self.db, self.student, "想看德国政策 PRIVATE")
        self.assertFalse(self.rows(StudentLifeInterest))
        self.assertFalse(self.rows(StudentNotifyOutbox))
        self.ask("退订")
        self.assertFalse(self.rows(StudentUpsellLead))
        from services import upsell_service
        self.assertFalse(upsell_service.consent_to_dict(self.db, self.student)["consent"])

    def test_private_questions_in_supported_languages_stay_local(self):
        with patch.multiple(settings, mock_base_services=False, public_model_enabled=True,
                            deepseek_enabled=True, deepseek_api_key="synthetic", memory_external_enabled=True):
            for question in ("my application status", "show my grades", "meine Noten", "meine Rechnung",
                             "私の成績", "支払い状況", "我喜欢深色，先别记", "do not remember this"):
                clients.deepseek_chat([{"role":"user","content":question}],private_query=True)
            self.http.assert_not_called()

    def test_model_reply_schema_and_metrics(self):
        import json
        from io import BytesIO
        with patch.multiple(settings, mock_base_services=False, public_model_enabled=True,
                            deepseek_enabled=True, deepseek_api_key="synthetic", memory_external_enabled=False):
            def answer(content):
                data = dict(choices=[dict(message=dict(content=content))],
                            usage=dict(prompt_tokens="bad", prompt_cache_hit_tokens=[]))
                with patch.object(clients.urlrequest, "urlopen", return_value=BytesIO(json.dumps(data).encode())):
                    return chat._deepseek_fallback(self.db,self.student,"如何背单词",reason="unmatched_question")
            self.assertIsNone(answer({"text":"格式不符"}))
            self.assertEqual(answer("建议分组复习")["reply"], "建议分组复习")

    def test_no_business_or_history_in_external_model(self):
        import json
        with patch.multiple(settings, mock_base_services=False, public_model_enabled=True,
                            deepseek_enabled=True, deepseek_api_key="synthetic"):
            clients.deepseek_chat([{"role": "user", "content": "我的账单到底是多少"}])
            self.http.assert_not_called()
            clients.deepseek_chat([{"role": "system", "content": "PRIVATE-MEMORY"},
                                   {"role": "user", "content": "如何背单词"}])
            self.assertNotIn("PRIVATE", json.loads(self.http.call_args.args[0].data)["messages"][0]["content"])

    def test_private_fallback_blocks_business_or_care_even_when_enabled(self):
        with patch.multiple(settings, mock_base_services=False, public_model_enabled=True,
                            deepseek_enabled=True, deepseek_api_key="synthetic", memory_external_enabled=True):
            for msg in ["我的账单到底是多少", "我想自残", "请帮我撤销授权", "我需要退费"]:
                clients.deepseek_chat([{"role": "user", "content": msg}], private_query=True)
            self.http.assert_not_called()

    def test_approved_memory_context_requires_flag_and_sanitizes_pii(self):
        import json
        with patch.multiple(settings, mock_base_services=False, public_model_enabled=True,
                            deepseek_enabled=True, deepseek_api_key="synthetic",
                            memory_external_enabled=True):
            clients.deepseek_chat(
                [{"role": "system", "content": "PRIVATE-MEMORY email a@b.com phone 13812345678"},
                 {"role": "user", "content": "如何背单词"}],
                trusted_context=True,
            )
            first = json.loads(self.http.call_args.args[0].data)
            self.assertIn("PRIVATE-MEMORY", first["messages"][0]["content"])
            self.assertNotIn("13812345678", first["messages"][0]["content"])
            self.assertNotIn("a@b.com", first["messages"][0]["content"])
            self.assertEqual(first["messages"][-1]["content"], "请列出三条通用的单词记忆方法。")

            self.http.reset_mock()
            clients.deepseek_chat(
                [{"role": "user", "content": "我的目标是什么，电话 13812345678"}],
                private_query=True,
            )
            second = json.loads(self.http.call_args.args[0].data)
            self.assertIn("我的目标是什么", second["messages"][-1]["content"])
            self.assertNotIn("13812345678", second["messages"][-1]["content"])

            self.http.reset_mock()
            clients.deepseek_chat([{"role": "user", "content": "我的目标是什么"}])
            self.http.assert_not_called()

        with patch.multiple(settings, mock_base_services=False, public_model_enabled=True,
                            deepseek_enabled=True, deepseek_api_key="synthetic",
                            memory_external_enabled=False):
            clients.deepseek_chat(
                [{"role": "system", "content": "PRIVATE-MEMORY"},
                 {"role": "user", "content": "如何背单词"}],
                trusted_context=True,
            )
            third = json.loads(self.http.call_args.args[0].data)
            self.assertNotIn("PRIVATE-MEMORY", third["messages"][0]["content"])

    def test_critical_offline_phrases(self):
        for text, lang, word in [("試験はいつですか", "ja", "考试"), ("查询 my exam time", "zh", "考试"),
                                 ("talk to a human", "en", "转人工"), ("abbrechen", "de", "取消"),
                                 ("unsubscribe", "en", "退订"), ("救急", "ja", "紧急")]:
            self.assertIn(word, language.normalize_input(text, lang))
        self.http.assert_not_called()

    def test_multiple_queries_not_exam_submission(self):
        for text in ["查考试时间和申请进度", "查申请进度和考试时间", "查询成绩，再看一下申请进度"]:
            self.assertNotEqual(chat.classify_intent(text), "exam_apply")
            self.assertEqual(set(self.ask(text)["data"]["queries"]), {"academic_query", "progress_query"})


if __name__ == "__main__":
    unittest.main()
