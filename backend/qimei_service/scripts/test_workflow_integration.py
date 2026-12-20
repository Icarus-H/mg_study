"""M4-03 / EX-02 接入回归：内存数据库 + 合成工作流输出，不请求真实平台。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import settings
from db import Base
from deps import AuthUser
from models import (
    StudentChatFeedback, StudentComplaint, StudentInfo, StudentNotifyOutbox,
    StudentProfileDetail,
)
from services import chat_service, complaint_service, workflow_service


def field(value, quote, confidence=0.92, raw_value=None):
    return {
        "value": value,
        "raw_value": raw_value if raw_value is not None else value,
        "confidence": confidence,
        "evidence": [{"quote": quote}],
    }


class WorkflowIntegrationTest(unittest.TestCase):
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
        self.student = StudentInfo(id=1, user_id=11, student_no="S1")
        self.db.add(self.student)
        self.db.commit()
        ctx = patch.multiple(
            settings,
            mock_base_services=True,
            translation_enabled=False,
            deepseek_enabled=False,
        )
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_intent_recognition(self):
        self.assertEqual(chat_service.classify_intent("我要投诉顾问没有回复我"), "feedback_submit")
        self.assertEqual(chat_service.classify_intent("帮我更新档案：目标国家德国，GPA 3.7，雅思 7.0"), "profile_info")
        self.assertNotEqual(chat_service.classify_intent("我的GPA是多少"), "profile_info")
        self.assertEqual(chat_service.classify_intent("我雅思7分"), "profile_info")
        self.assertNotEqual(chat_service.classify_intent("我雅思7分能申请德国吗"), "profile_info")

    def test_complaint_m4_summary_and_notify(self):
        with patch.object(workflow_service, "summarize_complaint", return_value={
            "summary": "顾问长期未回复申请进度", "category": "院校申请",
        }), patch.object(complaint_service, "notify_send") as notify:
            res = complaint_service.submit_from_chat(
                self.db, self.student, content="我投诉顾问一直不回我消息，申请进度也不告诉我。",
                session_id=None, message_id=None,
            )
        self.assertTrue(res["data"]["submitted"])
        row = self.db.scalar(select(StudentComplaint))
        self.assertEqual(row.summary_source, "m4_03")
        self.assertEqual(row.category, "院校申请")
        self.assertEqual(row.summary, "顾问长期未回复申请进度")
        self.assertEqual(notify.call_count, 0)  # 无班主任/团队成员，不通知
        self.assertIn("已收到你的反馈", res["reply"])

    def test_complaint_fallback_masks_contact(self):
        with patch.object(workflow_service, "summarize_complaint", return_value=None), \
                patch.object(complaint_service, "notify_send"):
            res = complaint_service.submit_from_chat(
                self.db, self.student,
                content="签证被拒了，请打13812345678或发a@b.com联系我。",
                session_id=None, message_id=None,
            )
        row = self.db.scalar(select(StudentComplaint))
        self.assertEqual(row.summary_source, "rule")
        self.assertEqual(row.category, "签证办理")
        self.assertNotIn("13812345678", row.summary)
        self.assertNotIn("a@b.com", row.summary)
        self.assertTrue(res["data"]["submitted"])

    def test_profile_mapping_requires_evidence_and_drops_pii(self):
        content = "帮我更新档案：目标国家德国，GPA 3.7，雅思 7.0，我电话13812345678"
        fields = {
            "gpa": field("3.7", "GPA 3.7"),
            "ielts": field("7.0", "雅思 7.0"),
            "intended_country": field("德国", "目标国家德国"),
            "phone": field("13812345678", "我电话13812345678"),
            "target_major": field("计算机", "想读计算机"),
        }
        updates, labels, skipped = workflow_service.profile_updates_from_fields(fields, content)
        self.assertEqual(updates["gpa"], "3.7")
        self.assertEqual(updates["language_scores"], {"IELTS": "7.0"})
        self.assertEqual(updates["target_country"], "德国")
        self.assertNotIn("target_major", updates)
        self.assertIn("phone", skipped)
        self.assertNotIn("13812345678", str(updates))
        self.assertIn("GPA", labels)
        self.assertIn("语言成绩", labels)

    def test_profile_low_confidence_or_fake_quote_ignored(self):
        content = "帮我更新档案：GPA 3.7"
        fields = {
            "gpa": field("3.7", "GPA 3.7", confidence=0.5),
            "intended_country": field("德国", "目标国家德国", confidence=0.95),
        }
        updates, labels, _ = workflow_service.profile_updates_from_fields(fields, content)
        self.assertEqual(updates, {})
        self.assertEqual(labels, [])

    def test_profile_reply_updates_pending_confirmation(self):
        content = "帮我更新档案：目标国家德国，GPA 3.7，雅思 7.0"
        fields = {
            "gpa": field("3.7", "GPA 3.7"),
            "ielts": field("7.0", "雅思 7.0"),
            "intended_country": field("德国", "目标国家德国"),
        }
        with patch.object(chat_service.workflow_service, "extract_profile_fields", return_value=fields):
            res = chat_service._profile_info_reply(self.db, self.user, self.student, content)
        row = self.db.scalar(select(StudentProfileDetail))
        self.assertEqual(row.gpa, "3.7")
        self.assertEqual(row.target_country, "德国")
        self.assertEqual(row.language_scores, {"IELTS": "7.0"})
        self.assertEqual(row.confirmed_by_student, 0)
        self.assertIn("待确认", res["reply"])
        self.assertTrue(res["data"]["profile_update"]["pending_confirmation"])

    def test_submit_complaint_stores_and_notifies_team(self):
        self.student.class_teacher_id = 77
        self.db.add(StudentNotifyOutbox(
            user_id=77, notification_type="seed", title="seed", content="seed", target_url="/qimei/",
        ))
        self.db.commit()
        with patch.object(workflow_service, "summarize_complaint", return_value={
            "summary": "投诉摘要", "category": "生活服务",
        }), patch.object(complaint_service, "notify_send", return_value={"send_status": "sent"}) as notify:
            complaint_service.submit_from_chat(
                self.db, self.student, content="住宿安排有问题", session_id=None, message_id=None,
            )
        self.assertEqual(notify.call_count, 1)
        kwargs = notify.call_args.kwargs
        self.assertEqual(kwargs["user_id"], 77)
        self.assertEqual(kwargs["notification_type"], "qimei_complaint")
        self.assertEqual(kwargs["related_type"], "student_complaint")


if __name__ == "__main__":
    unittest.main()
