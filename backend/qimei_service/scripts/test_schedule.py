import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
import test_notification_delivery as fixture
import models as m
from sqlalchemy import select
from services import academic_service as academic, chat_service as chat


class Schedule(unittest.TestCase):
    session = fixture.DeliveryTest.session
    transport = fixture.DeliveryTest.transport

    def setUp(self):
        fixture.DeliveryTest.setUp(self)
        self.responses = [fixture.reply("sent", log_id=i) for i in range(500,530)]
        self.person = self.db.get(m.StudentInfo,1)

    def test_time(self):
        base = datetime(2026,12,18,18)
        for t,h,minute in [("明天早上八点",8,0),("明天早上8点",8,0),("明天下午三点",15,0),
                            ("明天下午3点半",15,30),("明天柏林时间上午8点",15,0),("明天北京时间上午8点",8,0)]:
            self.assertEqual(chat._parse_remind_time(t,base=base),datetime(2026,12,19,h,minute), t)
        self.assertEqual(chat._parse_remind_time("20分钟后",base=base),base+timedelta(minutes=20))
        self.assertEqual(chat._parse_remind_time("每个工作日八点",base=base),datetime(2026,12,21,8))
        for t in ["明天","明天早上","明天25点","明天8点或9点","明天8:70","2027-02-30 08:00",
                  "2027-03-28 柏林02:30","2027-10-31 柏林02:30","明天当地时间8点","今天9点"]:
            self.assertIsNone(chat._parse_remind_time(t,base=base),t)

    def test_confirm_then_cancel_newest(self):
        later = academic.create_custom_reminder(self.db,self.person,title="最晚",remind_at=self.t+timedelta(days=4))
        ask = chat._start_custom_reminder(self.db,self.person,None,"明天八点提醒我交材料",self.student)
        self.assertIn("确认",ask["reply"])
        self.assertEqual(len(self.db.scalars(select(m.StudentCustomReminder)).all()),1)
        def answer(text):
            return chat._handle_custom_reminder_flow(self.db,self.person,chat._active_flow(self.db,1),text,self.student)
        item = answer("确认设置")["data"]["reminder"]
        ask = chat._start_custom_reminder(self.db,self.person,None,"取消提醒",self.student)
        self.assertIn("交材料",ask["reply"])
        self.assertEqual(self.db.get(m.StudentCustomReminder,item["id"]).status,"pending")
        answer("确认取消")
        self.assertEqual(self.db.get(m.StudentCustomReminder,item["id"]).status,"cancelled")
        self.assertEqual(self.db.get(m.StudentCustomReminder,later["id"]).status,"pending")

    def test_spring_forward_and_timeout(self):
        first = datetime(2027,3,27,15)
        with patch.object(academic,"now",return_value=datetime(2026,12,18)):
            k = academic.create_custom_reminder(self.db,self.person,title="上课",remind_at=first,
                         repeat_rule="daily",timezone="Europe/Berlin")["id"]
        self.assertEqual(academic.scan_custom_reminders(self.db,current=first)["sent"],1)
        self.assertEqual(self.db.get(m.StudentCustomReminder,k).remind_at,datetime(2027,3,28,14))
        self.responses=[TimeoutError()]
        for _ in range(2):
            academic.scan_custom_reminders(self.db,current=first+timedelta(days=1))
        self.assertEqual(len(self.sent),2)

    def test_reschedule_rejects_duplicate_and_cancel_is_idempotent(self):
        from exceptions import ApiError
        days = [self.t.date()+timedelta(days=n) for n in (17,24)]
        a,b = [academic.create_exam_application(self.db,self.person,country="德国",exam_name="DSH",
                                                exam_date=str(day)) for day in days]
        with self.assertRaises(ApiError):
            academic.change_exam(self.db,self.student,a["id"],str(days[1]))
        for _ in range(2):
            self.assertEqual(academic.change_exam(self.db,self.student,a["id"],None)["status"], "cancelled")
        rows = self.db.scalars(select(m.StudentCustomReminder).filter_by(status="pending")).all()
        self.assertEqual([r.related_id for r in rows], [b["id"], b["id"]])

    def test_exam(self):
        day = self.t.date()+timedelta(days=7)
        def apply():
            return academic.create_exam_application(self.db,self.person,country="德国",exam_name="DSH",exam_date=str(day))
        item = apply()
        self.assertEqual(apply()["id"],item["id"])
        academic.change_exam(self.db,self.student,item["id"],str(day+timedelta(days=4)))
        academic.change_exam(self.db,self.student,item["id"],None)
        rows=self.db.scalars(select(m.StudentCustomReminder)).all()
        self.assertEqual(len(rows),4)
        self.assertTrue(all(r.status=="cancelled" for r in rows))

    def test_score_zero(self):
        self.db.add_all([m.StudentScore(student_id=1,course_name="课",score=x) for x in [None,0]])
        self.db.commit()
        result=academic.list_scores(self.db,self.person)
        self.assertEqual(result["average"],0)
        self.assertEqual({x["publication"] for x in result["scores"]},{"unknown","published"})
        self.assertIsNone(result["synced_at"])

    def test_repeat_sync(self):
        new = self.t + timedelta(days=3)
        result = academic.update_deadline(self.db,self.manager,1,{"deadline":new})
        self.assertEqual(result["notified_students"],1)
        replay = academic.update_deadline(self.db,self.manager,1,{"deadline":new})
        self.assertEqual((replay["changes"],replay["notified_students"]),([],0))
        self.assertEqual(len(self.sent),1)

    def test_ambiguous_reminder_requires_new_time(self):
        for value in ("明天三点一刻", "2027-02-30 08:00", "明早八点半左右","明天纽约和巴黎八点",
                      "明天巴黎8点", "明天晚上十二点", "明天几点", "明天八点十五分或者九点"):
            self.assertIsNone(chat._parse_remind_time(value,base=datetime(2026,12,18,18)),value)

    def test_local_api_time_and_invalid_date(self):
        from routers.academic import CustomReminderCreate,create_custom_reminder
        from exceptions import ApiError
        with patch.object(academic,"now",return_value=datetime(2026,12,18)):
            def submit(value):
                return create_custom_reminder(CustomReminderCreate(title="学习",remind_at=value,timezone="Europe/Berlin"),
                                              self.student,self.db)["data"]
            for value in ["2027-03-28 02:30","2027-10-31 02:30","2027-06-01"]:
                with self.assertRaises(ApiError):
                    submit(value)
            result=submit("2027-06-01 08:00")
            self.assertEqual(result["remind_at"],"2027-06-01 14:00:00")
            self.assertEqual(result["local_time"],"2027-06-01 08:00:00")
