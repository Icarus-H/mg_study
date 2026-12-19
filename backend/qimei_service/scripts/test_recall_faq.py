"""召回和公开问题排行的内存数据库验收。"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import settings
from db import Base
from deps import _load_user
from exceptions import ApiError
from models import (
    StudentChatMessage, StudentInfo, StudentNotifyOutbox, StudentPsychProfile,
    StudentTeamMember, SysRole, SysUser,
)
from services import psych_service, chat_service


class RecallFaqTest(unittest.TestCase):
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
        ctx = patch.multiple(settings, mock_base_services=True, silence_recall_days=7,
                             audit_system_operator_id="701")
        ctx.start()
        self.addCleanup(ctx.stop)
        self.t = datetime(2026, 4, 1, 10)
        self.profile = StudentPsychProfile(student_id=1, last_interaction_time=self.t)
        self.db.add_all([StudentInfo(id=1, user_id=1, student_no="S1", create_time=self.t),
                         self.profile, StudentTeamMember(student_id=1, user_id=2,
                                                        team_role="main_consultant", is_primary=1)])
        for uid, role in enumerate(["student", "sales", "manager", "sales", "teacher"], 1):
            self.db.add_all([SysRole(id=uid, role_code=role, role_name=role),
                             SysUser(id=uid, username=role, real_name=role, role_id=uid,
                                     user_type="student" if uid == 1 else "employee")])
        self.db.commit()

    def scan(self, days, seconds=0):
        return psych_service.run_silence_recall_scan(self.db, current=self.t + timedelta(days=days, seconds=seconds))

    def recipients(self):
        return list(self.db.scalars(select(StudentNotifyOutbox.user_id).order_by(StudentNotifyOutbox.id)))

    def contact(self, uid, event, outcome="unreachable"):
        from services import recall_service
        return recall_service.feedback(self.db, _load_user(self.db, uid), event, outcome,
                                       current=self.t + timedelta(days=9, hours=1))

    def test_time_boundaries_assignment_and_escalation(self):
        for day in [7, 8, 9]:
            self.assertEqual(self.scan(day, -1)["sent"], 0)
            self.assertEqual(self.scan(day)["sent"], 1)
            self.assertEqual(self.scan(day)["sent"], 0)
        self.assertEqual(self.recipients(), [1, 1, 2])
        self.assertEqual(self.profile.risk_level, "low")
        from services import recall_service
        event = recall_service.pending(self.db, _load_user(self.db, 2))[0]["event_id"]
        for uid in (1, 3, 4, 5):
            with self.assertRaises(ApiError):
                self.contact(uid, event)
            self.db.rollback()
        self.assertEqual(self.contact(2, event)["stage"], "manager")
        with self.assertRaises(ApiError):
            self.contact(2, event)
        self.db.rollback()
        self.scan(17)
        self.assertEqual(self.recipients(), [1, 1, 2, 3])
        self.assertFalse(recall_service.pending(self.db, _load_user(self.db, 2)))
        self.assertEqual(len(recall_service.pending(self.db, _load_user(self.db, 3))), 1)

    def test_reply_stops_cycle_then_restarts(self):
        self.scan(7)
        self.profile.last_interaction_time = self.t + timedelta(days=7, hours=2)
        self.db.commit()
        self.scan(8)
        self.scan(9)
        self.assertEqual(self.recipients(), [1])
        self.scan(15)
        self.assertEqual(self.recipients(), [1, 1])
        self.assertEqual(self.db.scalars(select(StudentNotifyOutbox)).all()[-1].notification_type, "silence_recall")

    def test_replied_after_alert_or_contacted_cannot_escalate(self):
        for day in [7, 8, 9]:
            self.scan(day)
        from services import recall_service
        event = recall_service.pending(self.db, _load_user(self.db, 2))[0]["event_id"]
        self.profile.last_interaction_time = self.t + timedelta(days=9, minutes=5)
        self.db.commit()
        with self.assertRaises(ApiError):
            self.contact(2, event)
        self.db.rollback()
        self.assertFalse(recall_service.pending(self.db, _load_user(self.db, 2)))
        self.assertEqual(self.recipients(), [1, 1, 2])

    def test_contacted_closes(self):
        for day in [7, 8, 9]:
            self.scan(day)
        from services import recall_service
        event = recall_service.pending(self.db, _load_user(self.db, 2))[0]["event_id"]
        self.assertEqual(self.contact(2, event, "contacted")["stage"], "closed")
        self.scan(19)
        self.assertEqual(self.recipients(), [1, 1, 2])

    def test_no_consultant_goes_to_manager(self):
        self.db.get(SysUser, 2).status = "disabled"
        self.db.commit()
        for day in [7, 8, 9]:
            self.scan(day)
        self.assertEqual(self.recipients(), [1, 1, 3])

    def test_inactive_account_not_contacted(self):
        self.db.get(SysUser,1).status = "disabled"
        self.db.commit()
        self.assertFalse(self.scan(7)["sent"])
        self.assertFalse(self.recipients())

    def test_timeout_reconciliation_respects_reply_and_time(self):
        from services import recall_service as recall
        approved = {"code":0, "data":{"audit_status":"approved", "audit_log_id":1}}
        manager = _load_user(self.db, 3)
        with patch.object(settings, "mock_base_services", False), patch("clients._post_json") as post:
            post.side_effect = [approved, TimeoutError(), approved, approved, TimeoutError()]
            self.assertEqual(self.scan(7)["unknown"],1)
            item, = recall.unresolved(self.db, manager)
            check = dict(reference="ticket-1", outcome="sent", log_id=707)
            at = self.t + timedelta(days=8)
            def resolve(user, event, data):
                return recall.reconcile(self.db, user, event, data, current=at)
            with self.assertRaises(ApiError):
                resolve(_load_user(self.db,2), item["event_id"], check)
            with self.assertRaises(ApiError):
                resolve(manager, item["event_id"], dict(check,log_id=None))
            self.assertEqual(resolve(manager, item["event_id"],check)["status"],"sent")
            self.assertFalse(recall.unresolved(self.db,manager))
            self.assertEqual(self.scan(8)["sent"], 0)
            self.assertEqual(self.scan(9)["unknown"],1)
            second, = recall.unresolved(self.db, manager)
            with self.assertRaises(ApiError):
                resolve(manager, second["event_id"], check)
            self.profile.last_interaction_time = self.t + timedelta(days=9,seconds=1)
            self.db.commit()
            self.assertFalse(recall.unresolved(self.db,manager))
            with self.assertRaises(ApiError):
                resolve(manager, second["event_id"], dict(check,log_id=708))
            self.assertEqual(post.call_count,5)

    def test_not_accepted_requires_proof_before_retry(self):
        from services import recall_service as recall
        approved = {"code":0, "data":{"audit_status":"approved", "audit_log_id":1}}
        user = _load_user(self.db,3)
        with patch.object(settings,"mock_base_services",False), patch("clients._post_json") as post:
            post.side_effect = [approved, TimeoutError(), approved, approved,
                                {"code":0,"data":{"send_status":"sent","retry_count":0,"log_id":123}}]
            self.assertEqual(self.scan(7)["unknown"],1)
            item, = recall.unresolved(self.db,user)
            at = self.t+timedelta(days=7,hours=2)
            body = {"outcome":"not_accepted"}
            with self.assertRaises(ApiError):
                recall.reconcile(self.db,user,item["event_id"],body,current=at)
            recall.reconcile(self.db,user,item["event_id"],dict(body,reference="ticket"),current=at)
            self.assertFalse(self.scan(7)["sent"])
            self.assertEqual(self.scan(8)["sent"],1)
            self.assertEqual(self.recipients(),[1,1])

    def test_timeout_never_advances_or_repeats(self):
        with patch.object(settings, "mock_base_services", False), patch("clients._post_json") as post:
            post.side_effect = [{"code": 0, "data": {"audit_status": "approved", "audit_log_id": 1}}, TimeoutError()]
            self.assertEqual(self.scan(7)["unknown"], 1)
            self.scan(8)
            self.scan(9)
            self.assertEqual(post.call_count, 2)
        self.assertIsNone(self.profile.last_silence_recall_time)
        self.assertEqual(self.recipients(), [1])

    def test_faq_window_public_only(self):
        self.db.add(StudentInfo(id=2, user_id=9, student_no="S2"))
        def add(intent, content, ago=1, role="user", sid=1):
            self.db.add(StudentChatMessage(student_id=sid, session_id=1, role=role, intent_code=intent,
                                           content=content, create_time=self.t - timedelta(days=ago)))
        for _ in range(6):
            add("emotion_chat", "隐私原话")
            add("academic_query", "成绩怎么查", 31)
            add("academic_query", "成绩怎么查", role="assistant")
            add("academic_query", "成绩怎么查", -1)
            add("progress_query", "私人备注")
        for _ in range(4):
            add("progress_query", "张三的申请进度怎么查？", 30, sid=2)
        for _ in range(3):
            add("academic_query", "考试时间怎么查？")
        for _ in range(2):
            add("overseas_life", "当地交通怎么坐？")
        add("academic_query", "成绩怎么查")
        self.db.commit()
        result = chat_service.popular_questions(self.db, current=self.t)
        self.assertEqual(result, ["如何查看申请进度？", "如何查询考试时间？", "当地交通有哪些出行方式？"])

    def test_faq_ties_and_less_than_three(self):
        for intent, content in [("academic_query", "成绩怎么查"), ("progress_query", "申请进度")]:
            self.db.add(StudentChatMessage(student_id=1, session_id=2, role="user", intent_code=intent,
                                           content=content, create_time=self.t))
        self.db.commit()
        self.assertEqual(chat_service.popular_questions(self.db, current=self.t),
                         ["如何查看申请进度？", "如何查看考试成绩？"])

    def test_reassignment_revokes_old_recipient(self):
        from services import recall_service
        for day in [7, 8, 9]:
            self.scan(day)
        event = recall_service.pending(self.db, _load_user(self.db, 2))[0]["event_id"]
        self.db.scalar(select(StudentTeamMember)).user_id = 4
        self.db.commit()
        with self.assertRaises(ApiError):
            self.contact(2, event)
        self.db.rollback()
        self.scan(10)
        self.assertEqual(self.recipients(), [1, 1, 2, 4])

    def test_no_manager_retries_after_assignment(self):
        from services import recall_service
        self.db.get(SysUser, 3).status = "disabled"
        self.db.commit()
        for day in [7, 8, 9]:
            self.scan(day)
        event = recall_service.pending(self.db, _load_user(self.db, 2))[0]["event_id"]
        self.assertEqual(self.contact(2, event)["status"], "unassigned")
        self.assertEqual(self.scan(10)["unassigned"], 1)
        self.db.get(SysUser, 3).status = "normal"
        self.db.commit()
        self.assertEqual(self.scan(11)["manager"], 1)
        self.assertEqual(self.recipients(), [1, 1, 2, 3])

    def test_decline_and_failed_delivery_do_not_advance(self):
        approved = {"code": 0, "data": {"audit_status": "approved", "audit_log_id": 1}}
        with patch.object(settings, "mock_base_services", False), patch("clients._post_json") as post:
            post.side_effect = [{"code": 0, "data": {"audit_status": "rejected"}},
                                approved, {"code": 0, "data": {"send_status": "failed"}},
                                approved, {"code": 0, "data": {"send_status": "sent", "retry_count": 0, "log_id": 3}}]
            self.assertEqual(self.scan(7)["blocked"], 1)
            self.assertEqual(post.call_args.args[1]["operator_id"], 701)
            self.assertEqual(self.scan(7)["failed"], 1)
            self.assertEqual(self.scan(7)["skipped"], 1)
            self.assertEqual(self.scan(8)["sent"], 1)
        self.assertEqual(self.db.scalars(select(StudentNotifyOutbox.notification_type)).all(),
                         ["silence_recall", "silence_recall"])

    def test_faq_empty(self):
        self.assertEqual(chat_service.popular_questions(self.db, current=self.t), [])


if __name__ == "__main__":
    unittest.main()
