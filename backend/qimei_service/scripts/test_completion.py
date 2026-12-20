"""独立后端闭环。仅用临时库和合成账号。"""
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch
from sqlalchemy import select, text
import test_notification_delivery as fixture
import models as m
from exceptions import ApiError
from services import (workspace_service as ws, student_events as events, lifecycle_service as life,
                      progress_service as progress, document_ai_service as docs, academic_service as academic,
                      upsell_service as planning, life_service as community)


class Completion(unittest.TestCase):
    session = fixture.DeliveryTest.session
    transport = fixture.DeliveryTest.transport

    def setUp(self):
        fixture.DeliveryTest.setUp(self)
        self.person = self.db.get(m.StudentInfo, 1)
        self.responses = [fixture.reply("sent", log_id=i) for i in range(200, 240)]

    def test_entries(self):
        options = ws.list_guardian_authorizations(self.db, self.student)
        self.assertEqual(sorted(o["scope"] for o in options["scope_options"] if o["enabled"]),
                         options["supported_scopes"])
        self.assertTrue(all(o["reason"] for o in options["scope_options"] if not o["enabled"]))
        ticket = events.version("task", self.task)
        self.task.status = "done"
        self.db.commit()
        result = events.resolve(self.db, self.student, "task", self.task.id, ticket)
        self.assertTrue(result["changed"])
        self.assertTrue(result["completed"])
        self.assertIn("tasks", result["destination"]["path"])

    def test_offer_review(self):
        from services import offer_changes as changes
        k = life.create_offer(self.db, self.manager, dict(student_id=1, school="A"))["offer"]["id"]
        current = life.decide_offer(self.db, self.student, k, {"decision":"accept"})["offer"]
        data = dict(revision=current["revision"], decision="decline", confirmed=True)
        def request():
            return changes.request(self.db, self.student, k, data)["id"]
        key = request()
        self.assertEqual(key, request())
        changes.finish(self.db, self.student, key, "withdraw", {})
        with self.assertRaises(ApiError):
            changes.finish(self.db, self.manager, key, "approve", {"reference":"ref"})
        key = request()
        with self.assertRaises(ApiError):
            changes.finish(self.db, self.student, key, "approve", {"reference":"ref"})
        changes.finish(self.db, self.manager, key, "approve", {"reference":"ref"})
        self.assertEqual(self.db.get(m.StudentOffer, k).status, "declined")
        self.assertFalse(life.get_lifecycle(self.db, self.student)["remaining"])
        self.assertEqual(changes.history(self.db, self.student)[0]["status"], "approved")

    def test_diffs(self):
        for i,body in enumerate(("原段\n保留", "修订\n保留", "隐藏"),1):
            self.db.add(m.StudentDocument(id=i, student_id=1, title="申请", doc_type="ps",
                          previous_id=i-1 or None, is_current=int(i!=1), version_no=i,
                          status="ai_draft" if i==3 else "pending_student", content=body))
        self.db.commit()
        items = progress.list_documents(self.db,self.student)["items"]
        self.assertEqual(len(items),1)
        change = items[0]["comparison"]["changes"][0]
        self.assertEqual((change["before"],change["after"]), (["原段"],["修订"]))
        self.db.get(m.StudentDocument,1).student_id=9
        self.db.commit()
        self.assertFalse(progress.list_documents(self.db,self.student)["items"][0]["comparison"]["changes"])

    def test_full_evidence(self):
        for i in range(15):
            self.db.add(m.StudentMaterial(id=i+1,student_id=1,title="材料",content="a"*210))
        self.db.commit()
        first=docs._evidence(self.db,1)
        self.db.get(m.StudentMaterial,1).content+="旧材料更正"
        self.db.commit()
        self.assertNotEqual(first,docs._evidence(self.db,1))

    def test_enrollment(self):
        self.person.abroad_country="德国"
        self.db.add(m.ApplicationProgress(student_id=1,country="新加坡",stage="enrolled"))
        for country in ("德国","新加坡"):
            self.db.add(m.StudentOverseasResource(country=country, title="资料",category="study",status=1))
        self.db.commit()
        item=life.get_lifecycle(self.db,self.student)
        self.assertEqual([r["country"] for r in item["resources"]],["新加坡"])
        self.assertTrue(item["lifecycle"]["stage_evidence"])
        self.assertEqual(self.person.abroad_country,"德国")

    def test_score_readonly_metadata(self):
        # Only this synthetic fixture has the optional upstream fields.
        self.assertEqual(self.db.get_bind().dialect.name, "sqlite")
        self.db.execute(text("ALTER TABLE student_score ADD COLUMN publication_status VARCHAR(20)"))
        self.db.execute(text("ALTER TABLE student_score ADD COLUMN synced_at DATETIME"))
        for i,flag in enumerate(("absent","unpublished","published"),1):
            self.db.add(m.StudentScore(id=i,student_id=1,course_name="课程",score=0))
            self.db.flush()
            self.db.execute(text("UPDATE student_score SET publication_status=:flag, synced_at='2026-12-18 12:00:00' WHERE id=:i"),dict(flag=flag,i=i))
        self.db.commit()
        from services import psych_service
        from sqlalchemy.exc import SQLAlchemyError
        with patch("sqlalchemy.inspect", side_effect=SQLAlchemyError("offline")):
            with self.assertRaises(ApiError) as caught:
                academic.list_scores(self.db, self.person)
            self.assertEqual(caught.exception.http_status, 503)
        self.assertEqual(psych_service.recent_score_check(self.db,self.person)["count"], 1)
        self.assertEqual(len(docs._scores_text(self.db, 1)), 1)
        self.assertEqual(sum(row["score"] is not None
                             for row in ws.get_archive(self.db,self.student)["scores"]), 1)
        data=academic.list_scores(self.db,self.person)
        self.assertEqual(data["low_count"],1)
        self.assertTrue(data["synced_at"])
        self.assertEqual({r["publication"]:r["score"] for r in data["scores"]},
                         {"absent":None,"unpublished":None,"published":0.0})

    def test_feedback(self):
        self.db.add(m.OverseasLifeKnowledge(id=1,country="德国",category="transport",title="线路",content="示例"))
        self.db.commit()
        body=dict(action="correct",target_type="guide",target_id=1,reason="信息有误")
        key=community.community_action(self.db,self.person,body)["id"]
        self.assertEqual(key,community.community_action(self.db,self.person,body)["id"])
        with self.assertRaises(ApiError):
            community.review_action(self.db,self.student,key,{"outcome":"dismissed"})
        community.review_action(self.db,self.manager,key,{"outcome":"dismissed","result":"核对无误"})
        self.assertEqual(community.action_history(self.db,self.student)[0]["result"],"核对无误")

    def test_eligibility(self):
        self.db.add(m.CourseProject(project_name="德国硕士",target_audience="本科应届",
                                    tags=["最低雅思:6.5","入学季:2027秋"]))
        self.db.commit()
        def rec(**kwargs):
            return planning.recommend_projects(self.db,self.person,current_degree="本科",
                target_degree="硕士",stage="应届",country="德国",**kwargs)["items"]
        self.assertIn("雅思",rec()[0]["pending_checks"])
        self.assertFalse(rec(ielts=6.0))
        self.assertFalse(rec(ielts=7,intake="2027春"))
        self.assertTrue(rec(ielts=6.5,intake="2027秋"))


    def test_request_number_limits(self):
        from services.chat_service import _request_number
        for command, expected in (("继续第一项", 1), ("选择第二项", 2), ("第两项", 2),
                                  ("第十项", 10), ("十一", 11), ("继续第二十项", 20),
                                  ("继续第九十九项", 99), ("第99项", 99)):
            with self.subTest(command=command):
                self.assertEqual(_request_number(command), expected)
        for command in ("第零项", "第一百项", "第100项", "第一二项", "第2十项", "明天八点", "不要继续第一项"):
            with self.subTest(command=command):
                self.assertIsNone(_request_number(command))

    def test_queue_chinese_ordinals(self):
        from services import chat_service as chat
        with patch.multiple(chat.settings, mock_base_services=True, deepseek_enabled=False):
            def send(text, session=None):
                return chat.handle_chat(self.db, self.student, content=text, session_id=session, language="zh")

            sid = send("帮我报名雅思，同时明天8点提醒我交材料")["session_id"]
            for invalid in ("继续第零项", "继续第三项", "继续第十一项", "继续第一百项"):
                self.assertEqual(len(send(invalid, sid)["data"]["pending_requests"]), 2)
            preview = send("继续第二项", sid)
            self.assertEqual(preview["intent"], "custom_reminder")
            self.assertEqual(preview["data"]["remaining_requests"], 1)
            self.assertFalse(academic.list_custom_reminders(self.db, self.student))
            send("确认设置", sid)
            self.assertEqual(send("继续第一项", sid)["intent"], "exam_apply")
            self.assertEqual(chat._active_flow(self.db, 1, sid).flow_type, "exam_apply")
            self.assertEqual(len(academic.list_custom_reminders(self.db, self.student)), 1)
            self.assertFalse(academic.list_exam_applications(self.db, self.student)["items"])

    def test_queue(self):
        from services import chat_service as chat
        with patch.multiple(chat.settings, mock_base_services=True, deepseek_enabled=False):
            def send(text, session=None):
                return chat.handle_chat(self.db, self.student, content=text, session_id=session, language="zh")
            sid = send("帮我报名雅思，同时明天8点提醒我交材料")["session_id"]
            self.assertEqual(send("继续第2项", sid)["data"]["remaining_requests"], 1)
            self.assertNotIn("remaining_requests", send("继续下一项")["data"])
            self.assertIn("继续下一项", send("确认设置", sid)["reply"])
            self.assertEqual(len(academic.list_custom_reminders(self.db, self.student)), 1)
            self.assertFalse(send("继续下一项", sid)["data"]["submitted"])
            self.assertEqual(chat._active_flow(self.db, 1, sid).flow_type, "exam_apply")
            self.assertFalse(academic.list_exam_applications(self.db, self.student)["items"])
            send("放弃全部", sid)
            self.assertIsNone(chat._active_flow(self.db, 1, sid))

    def test_languages(self):
        from services import chat_service as chat
        with patch.multiple(chat.settings, mock_base_services=True, deepseek_enabled=False):
            for language, words in [("en", "cancel"), ("de","abbrechen"), ("ja","キャンセル")]:
                result = chat.handle_chat(self.db, self.student, content=words, language=language)
                self.assertEqual(result["reply_language"], language)
                self.assertNotIn("当前", result["reply"])

    def test_partial_weather(self):
        from services import agent_tools_service as tools
        current = {"time":"2026-12-19T10:00", "temperature_2m":False}
        data = {"current":current, "daily":{"temperature_2m_max":[None], "temperature_2m_min":[5]}}
        with patch.multiple(tools.settings, mock_base_services=False, weather_enabled=True), \
                patch.object(tools,"_http_json",return_value=data):
            def weather():
                return tools._handle_weather(self.db, self.person, "柏林天气")
            self.assertFalse(weather()["data"]["available"])
            current.update(temperature_2m=0, weather_code=[], apparent_temperature="none")
            self.assertTrue(weather()["data"]["available"])
            self.assertNotIn("最高",weather()["reply"])
            data["daily"] = "bad"
            self.assertTrue(weather()["data"]["available"])

    def test_queue_expiry(self):
        from services import chat_service as chat
        with patch.multiple(chat.settings, mock_base_services=True, deepseek_enabled=False):
            def send(text, session=None):
                return chat.handle_chat(self.db, self.student, content=text, session_id=session, language="zh")
            sid = send("帮我报名雅思，同时明天8点提醒我交材料")["session_id"]
            send("继续第2项", sid)
            send("确认设置", sid)
            row = self.db.scalar(select(m.StudentChatFlow).filter_by(session_id=sid,status="queued"))
            row.expires_at = chat.now() - timedelta(seconds=1)
            self.db.commit()
            self.assertIn("没有可继续", send("继续下一项", sid)["reply"])
            self.assertEqual(row.status, "expired")
            self.assertIsNone(chat._active_flow(self.db, 1, sid))

    def test_stop_beats_mixed_write(self):
        from services import chat_service as chat
        with patch.multiple(chat.settings, mock_base_services=True, deepseek_enabled=False):
            sid = chat.handle_chat(self.db, self.student, content="帮我报名雅思，同时明天8点提醒我交材料")["session_id"]
            result = chat.handle_chat(self.db, self.student, content="停止，帮我报名雅思", session_id=sid)
            self.assertEqual(result["intent"],"cancel")
            self.assertFalse(result["data"]["submitted"])
            self.assertIsNone(chat._active_flow(self.db, 1, sid))
