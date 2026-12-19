import unittest
from datetime import date, timedelta
from unittest.mock import patch
import test_notification_delivery as fixture
from models import StudentInfo, StudentKnowledgeEvidence as Evidence
from services import evidence, chat_service as chat, agent_tools_service as tools, language_service as lang


class Answers(unittest.TestCase):
    session=fixture.DeliveryTest.session
    transport=fixture.DeliveryTest.transport

    def setUp(self):
        fixture.DeliveryTest.setUp(self)
        self.person=self.db.get(StudentInfo,1)

    def store(self,region,topic,version=1,excerpt="合成证据段",**extra):
        data=dict(country=region,topic=topic,school="示例大学",project="测试",intake="2027秋",
                  excerpt=excerpt,version=version,source_url="https://example.org/sample",
                  reviewed_on=date.today(),valid_until=date.today()+timedelta(days=20),audience="示例")
        self.db.add(Evidence(**{**data,**extra}))
        self.db.commit()

    def test_region_topic_matrix(self):
        for region in ["德国","新加坡"]:
            for topic in ["费用","材料","项目","政策"]:
                self.store(region,topic,excerpt=region+topic)
        for region in ["德国","新加坡"]:
            for topic in evidence.TOPICS:
                answer=evidence.search(self.db,country=region,topic=topic,school="示例大学",project="测试",intake="2027秋")
                self.assertEqual(answer["answer"],region+topic)
                self.assertEqual(len(answer["sources"]),1)
                for field in ["country","topic","school","project","intake"]:
                    scope=dict(country=region,topic=topic,school="示例大学",project="测试",intake="2027秋")
                    scope[field]="其它"
                    self.assertEqual(evidence.search(self.db,**scope)["status"],"pending_review")

    def test_conflict(self):
        def result():
            return evidence.search(self.db,country="德国",topic="政策",school="示例大学",project="测试",intake="2027秋")
        self.store("德国","政策",valid_until=date.today()-timedelta(days=1))
        self.assertEqual(result()["status"],"pending_review")
        self.store("德国","政策",2,source_url="")
        self.assertEqual(result()["status"],"pending_review")
        self.store("德国","政策",3)
        self.store("德国","政策",3,"冲突")
        self.assertEqual(result()["status"],"conflict")

    def test_latest_review_expired_cannot_resurrect_older_version(self):
        from models import OverseasLifeKnowledge
        guide = OverseasLifeKnowledge(country="德国", category="transport", title="通勤", content="旧正文")
        self.db.add(guide)
        self.db.commit()
        for topic in ("政策", f"guide:{guide.id}"):
            scope = dict(school=None, project=None, intake=None)
            self.store("德国", topic, excerpt="旧正文", **scope)
            self.store("德国", topic, version=2, excerpt="已过期", **scope,
                       reviewed_on=date.today()-timedelta(days=2), valid_until=date.today()-timedelta(days=1))
        self.assertEqual(evidence.search(self.db, country="德国", topic="政策")["status"], "pending_review")
        self.assertEqual(evidence.guide_reviews(self.db, [guide])[guide.id]["status"], "pending_review")

    def test_ambiguous_intake_never_picks_first(self):
        self.store("德国", "政策", school=None, project=None)
        self.assertEqual(evidence.from_text(self.db, "德国2027秋和2028春政策", ["德国"], [])["status"],
                         "pending_review")

    def test_languages(self):
        for code,words in [("en",["human agent","cancel","exam time","unsubscribe","emergency"]),
                           ("de",["Mitarbeiter","abbrechen","Prüfungstermin","abbestellen","Notfall"]),
                           ("ja",["担当者","キャンセル","試験はいつ","配信停止","緊急"])]:
            for term,expected in zip(words,["转人工","取消操作","考试时间","退订","紧急求助"]):
                self.assertIn(expected,lang.normalize_input(term,code))
        self.person.abroad_country="德国"
        self.assertEqual(lang.resolve_language(self.person),"zh")

    def test_weather(self):
        self.person.abroad_country="新加坡"
        with patch.multiple(tools.settings,mock_base_services=False,weather_enabled=True), patch.object(tools,"_http_json") as call:
            self.assertFalse(tools.handle(self.db,self.person,"美国天气","weather")["data"]["available"])
            call.assert_not_called()
            call.return_value={"current":{"temperature_2m":0,"time":"2026-12-18T09:00"}}
            self.assertTrue(tools.handle(self.db,self.person,"柏林天气","weather")["data"]["retrieved_at"])
            call.side_effect=TimeoutError()
            self.assertFalse(tools.handle(self.db,self.person,"北京天气","weather")["data"]["available"])
        self.assertEqual(self.person.abroad_country,"新加坡")

    def test_units_and_cities(self):
        self.assertEqual(tools._handle_convert("1米换算成厘米")["data"]["result"],100)
        self.assertEqual(tools._handle_convert("1公里换算成千米")["data"]["result"],1)
        self.assertNotIn("data",tools._handle_convert("1公里等于多少米或英里"))
        self.assertEqual(tools._handle_convert("32°F等于多少°C")["data"]["result"],0)
        self.assertEqual(tools._handle_time(self.db,self.person,"洛杉矶几点")["data"]["timezone"],"America/Los_Angeles")
        self.assertFalse(tools._handle_time(self.db,self.person,"美国几点")["data"]["available"])

    def test_pick_mixed_request_then_stop(self):
        with patch.object(tools.settings, "mock_base_services", True):
            result = chat.handle_chat(self.db, self.student, content="帮我报名雅思，同时明天8点提醒我交材料")
            sid = result["session_id"]
            def reply(text):
                return chat.handle_chat(self.db, self.student, session_id=sid, content=text)
            self.assertIsNotNone(chat._active_flow(self.db, self.person.id, sid))
            self.assertFalse(reply("继续第3项")["data"]["submitted"])
            self.assertIn("确认设置", reply("继续第2项")["reply"])
            self.assertEqual(chat._active_flow(self.db, self.person.id, sid).flow_type, "custom_reminder")
            reply("停止")
            self.assertIsNone(chat._active_flow(self.db, self.person.id, sid))
            self.assertEqual(chat.academic_service.list_custom_reminders(self.db, self.student), [])

    def test_fully_specified_exam_needs_one_confirmation(self):
        with patch.object(tools.settings, "mock_base_services", True):
            preview = chat.handle_chat(self.db, self.student, content="帮我报名德国雅思考试 2030-06-16")
            self.assertIn("确认提交", preview["reply"])
            sid = preview["session_id"]
            self.assertEqual(chat._active_flow(self.db, self.person.id, sid).stage, "confirm")
            chat.handle_chat(self.db, self.student, session_id=sid, content="确认提交")
            self.assertEqual(len(chat.academic_service.list_exam_applications(self.db, self.student)["items"]), 1)
            self.assertIsNone(chat._active_flow(self.db, self.person.id, sid))

    def test_guide_review_matches_region_and_text(self):
        from models import OverseasLifeKnowledge
        from services import life_service
        row = OverseasLifeKnowledge(country="德国", category="transport", title="通勤", content="示例正文")
        self.db.add(row)
        self.db.commit()
        def lookup():
            return life_service.list_knowledge(self.db, country="德国")[0]
        self.assertEqual(lookup()["review_status"], "pending_review")
        self.store("德国", f"guide:{row.id}", excerpt=row.content, school=None, project=None, intake=None)
        self.assertEqual(lookup()["review_status"], "verified")
        self.assertTrue(lookup()["reviewed_at"])
        row.content = "已更新"
        self.db.commit()
        self.assertEqual(lookup()["review_status"], "pending_review")
        self.assertIsNone(lookup()["reviewed_at"])
        # 通用查询不能通过指南内部编号取回改版前的已复核旧文。
        result = evidence.search(self.db, country="德国", topic=f"guide:{row.id}")
        self.assertEqual(result["status"], "pending_review")
        self.assertEqual(result["sources"], [])
        self.assertNotIn("示例正文", result["answer"])

    def test_multi(self):
        with patch.object(tools.settings,"mock_base_services",True):
            for text in ["查考试时间和申请进度","查申请进度和考试时间","查询成绩，再看一下申请进度"]:
                result=chat.handle_chat(self.db,self.student,content=text)
                self.assertEqual(set(result["data"]["queries"]),{"academic_query","progress_query"})
            result=chat.handle_chat(self.db,self.student,content="帮我报名雅思，同时明天8点提醒我交材料")
            self.assertFalse(result["data"]["submitted"])
            self.assertEqual(len(result["data"]["pending_requests"]),2)
