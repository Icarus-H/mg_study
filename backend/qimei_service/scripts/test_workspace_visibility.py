"""学生申请、档案和摘要可见范围回归。仅使用合成数据和内存数据库。"""
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import Base
from deps import AuthUser
from exceptions import ApiError
from models import (
    ApplicationProgress, StudentApplicationTask, StudentCommunicationRecord,
    StudentInfo, StudentPsychProfile, SysUser,
)
from services import workspace_service as ws
from utils import now


class WorkspaceVisibilityTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        schema = MetaData()
        for table in Base.metadata.sorted_tables:
            copy = table.to_metadata(schema)
            if "id" in copy.c and copy.c.id.primary_key:
                copy.c.id.type = Integer()
        schema.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.student = AuthUser(11, "one", "One", "student", "student", "student")
        self.staff = AuthUser(20, "staff", "Staff", "employee", "sales", "sales")
        self.db.add_all([
            SysUser(id=11, username="one", real_name="One", user_type="student"),
            SysUser(id=20, username="staff", real_name="Staff", user_type="employee"),
            StudentInfo(id=1, user_id=11, student_no="A", class_teacher_id=20),
            StudentInfo(id=2, user_id=12, student_no="B"),
            ApplicationProgress(id=1, student_id=1, target_school="School", stage="submitted",
                                notes="PRIVATE-notes"),
            StudentApplicationTask(id=1, student_id=1, application_id=1, title="Visible",
                                   student_visible=1, owner_id=20, result="PRIVATE-result"),
            StudentApplicationTask(id=2, student_id=1, application_id=1, title="PRIVATE-task",
                                   student_visible=0, due_at=now()-timedelta(days=1), owner_id=11),
            StudentCommunicationRecord(id=1, student_id=1, application_id=1, title="Journal",
                                       source="student", recorded_by=11, content="My entry",
                                       ai_summary="PRIVATE-draft", decisions=["PRIVATE-decision"]),
            StudentCommunicationRecord(id=2, student_id=1, application_id=1, title="PRIVATE-log",
                                       source="staff", recorded_by=20, content="PRIVATE-content",
                                       ai_summary_confirmed=1, todos=["PRIVATE-followup"]),
            StudentPsychProfile(id=1, student_id=1, risk_level="PRIVATE-risk",
                                latest_emotion_tag="PRIVATE-emotion"),
        ])
        self.db.commit()

    def test_task_and_application_counts_match(self):
        tasks = ws.list_tasks(self.db, self.student)
        self.assertEqual(tasks["summary"], dict(total=1, todo=1, in_progress=0, done=0, overdue=0))
        self.assertEqual([t["id"] for t in tasks["items"]], [1])
        app = ws.list_applications(self.db, self.student)["items"][0]
        self.assertEqual((app["task_total"], app["task_open"], app["task_overdue"]), (1, 1, 0))
        self.assertNotIn("PRIVATE", str([tasks, app]))

    def test_detail_archive_and_journal(self):
        detail = ws.get_application(self.db, self.student, 1)["application"]
        archive = ws.get_archive(self.db, self.student)
        for data in (detail, archive):
            self.assertEqual([t["id"] for t in data["tasks"]], [1])
            self.assertEqual([c["content"] for c in data["communications"]], ["My entry"])
            self.assertNotIn("PRIVATE", str(data))
        self.assertNotIn("psych_summary", archive)
        self.assertEqual(archive["applications"][0]["task_total"], 1)
        self.assertEqual(ws.list_communications(self.db, self.student)["items"], detail["communications"])

    def test_summary_input_and_fallback(self):
        with patch.object(ws, "llm_invoke", return_value={"reply": "ok"}) as invoke:
            ws.ai_archive_summary(self.db, self.student)
        prompt = invoke.call_args.args[1]
        fallback = invoke.call_args.kwargs["fallback_text"]
        for text in (prompt, fallback):
            self.assertIn("Visible", text)
            self.assertNotIn("PRIVATE", text)
            self.assertNotIn("My entry", text)

    def test_visible_rows_are_selected_before_limit(self):
        for i in range(3, 56):
            self.db.add(StudentApplicationTask(id=i, student_id=1, application_id=1,
                                               title="PRIVATE", student_visible=0))
        self.db.commit()
        self.assertEqual([t["id"] for t in ws.get_application(self.db, self.student, 1)["application"]["tasks"]], [1])
        self.assertEqual([t["id"] for t in ws.get_archive(self.db, self.student)["tasks"]], [1])

    def test_wrong_student_and_mismatched_application_links(self):
        self.db.add(StudentApplicationTask(id=3, student_id=2, application_id=1,
                                           title="PRIVATE-other", student_visible=1))
        self.db.add(StudentCommunicationRecord(id=3, student_id=1, application_id=1,
                                              title="PRIVATE-wrong-author", source="student", recorded_by=12))
        self.db.commit()
        app = ws.get_application(self.db, self.student, 1)["application"]
        self.assertEqual(app["task_total"], 1)
        self.assertNotIn("PRIVATE", str(app))
        other = AuthUser(12, "two", "Two", "student", "student", "student")
        with self.assertRaises(ApiError) as error:
            ws.get_application(self.db, other, 1)
        self.assertEqual(error.exception.http_status, 403)

    def test_authorized_staff_preserve_internal_data(self):
        data = ws.get_archive(self.db, self.staff, 1)
        self.assertEqual(data["applications"][0]["task_total"], 2)
        self.assertEqual(data["psych_summary"]["risk_level"], "PRIVATE-risk")
        self.assertEqual(len(data["communications"]), 2)
        self.assertEqual(len(data["tasks"]), 2)

    def test_hidden_reminders_and_completion(self):
        with patch.object(ws, "_notify") as notify:
            ws.scan_task_reminders(self.db)
            ws.update_task(self.db, self.staff, 2, {"status": "done", "student_visible": "0"})
            notify.assert_not_called()
            ws.update_task(self.db, self.staff, 1, {"status": "done"})
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[1:3], (11, "task_done"))

    def test_historical_minutes_and_student_assignment(self):
        self.db.add(StudentApplicationTask(
            id=3, student_id=1, application_id=1, title="PRIVATE-from-minutes",
            description="来源：沟通记录 #2《PRIVATE-log》", student_visible=1, owner_id=11,
        ))
        self.db.commit()
        with patch.object(ws, "_notify") as notify:
            ws.update_task(self.db, self.staff, 3, {"status": "done"})
            ws.create_task(self.db, self.staff, dict(student_id=1, owner_id=11, title="PRIVATE", student_visible=0))
            notify.assert_not_called()
        self.assertEqual(ws.list_tasks(self.db, self.student)["summary"]["total"], 1)
        self.assertEqual(ws.list_applications(self.db, self.student)["items"][0]["task_total"], 1)

    def test_revoke_and_restore_visibility(self):
        for visible in (0, 1):
            ws.update_task(self.db, self.staff, 1, {"student_visible": visible})
            self.assertEqual(ws.list_tasks(self.db, self.student)["summary"]["total"], visible)
            self.assertEqual(ws.list_applications(self.db, self.student)["items"][0]["task_open"], visible)
            self.assertEqual(len(ws.get_application(self.db, self.student, 1)["application"]["tasks"]), visible)
            self.assertEqual(len(ws.get_archive(self.db, self.student)["tasks"]), visible)
            with patch.object(ws, "llm_invoke", return_value={"reply": ""}):
                summary = ws.ai_archive_summary(self.db, self.student)["summary"]
            self.assertEqual("Visible" in summary, bool(visible))

    def test_invalid_communication_link_rejected(self):
        with self.assertRaises(ApiError) as error:
            ws.create_communication(self.db, self.student, {"title": "Entry", "application_id": 999})
        self.assertEqual(error.exception.http_status, 400)

    def test_internal_minutes_do_not_publish_tasks(self):
        with patch.object(ws, "audit_write_or_raise"):
            result = ws.extract_todos_to_tasks(self.db, self.staff, 2)
        self.assertFalse(result["created"][0]["student_visible"])
        self.assertEqual(ws.list_tasks(self.db, self.student)["summary"]["total"], 1)


if __name__ == "__main__":
    unittest.main()
