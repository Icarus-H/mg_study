import unittest
from unittest.mock import patch
from datetime import datetime
import test_notification_delivery as fixture
import models as m
from services import life_service as life, upsell_service as planning, psych_service, care_preferences as prefs
from exceptions import ApiError


class Choices(unittest.TestCase):
    session=fixture.DeliveryTest.session
    transport=fixture.DeliveryTest.transport

    def setUp(self):
        fixture.DeliveryTest.setUp(self)
        self.person=self.db.get(m.StudentInfo,1)
        self.peer=m.StudentInfo(id=3,user_id=3,student_no="S3")
        self.db.add(self.peer)
        self.other=fixture.AuthUser(3,"p","P","student","student","student")
        self.db.commit()

    def test_changing_frequency_does_not_add_quiet_hours(self):
        morning = datetime(2026, 12, 18, 7, 0)
        self.assertTrue(prefs.allowed(self.db, 1, morning))
        prefs.save(self.db, self.person, dict(mode="weekly"))
        self.assertTrue(prefs.allowed(self.db, 1, morning))
        prefs.save(self.db, self.person, dict(quiet_start=22, quiet_end=8))
        prefs.save(self.db, self.person, dict(use_scores=True))
        self.assertFalse(prefs.allowed(self.db, 1, morning))

    def test_preferences(self):
        prefs.save(self.db,self.person,dict(mode="weekly",timezone="Europe/Berlin",quiet_start=22,quiet_end=8))
        t=datetime(2026,12,18,13)
        self.assertFalse(prefs.allowed(self.db,1,t))
        self.assertTrue(prefs.allowed(self.db,1,t.replace(hour=17)))
        self.assertFalse(prefs.allowed(self.db,1,t.replace(hour=17),t.date()))
        with patch.object(psych_service,"recent_score_check",side_effect=AssertionError):
            psych_service.build_mood_followup(self.db,self.person,dict(emotion_tag="难过",risk_level="medium"))
        prefs.save(self.db,self.person,dict(mode="paused"))
        self.assertFalse(prefs.allowed(self.db,1,t.replace(hour=18),recall=True))

    def post(self,visibility):
        return life.create_forum_post(self.db,self.person,self.student,dict(title="问题",category="other",
            visibility=visibility,country="德国",content="内容"),"中国")

    def test_post_privacy(self):
        with patch.object(life.settings,"forum_moderation_ready",False):
            with self.assertRaises(ApiError):
                self.post("public")
            with self.assertRaises(ApiError):
                self.post(None)
            self.assertEqual(self.post("private")["visibility"], "private")
        with patch.object(life.settings,"forum_moderation_ready",True):
            key=self.post("public")["id"]
            life.create_forum_reply(self.db,self.peer,self.other,key,"回复","中国")
        view=life.get_forum_post(self.db,self.peer,key)
        for item in (view,view["replies"][0]):
            self.assertTrue({"student_id","author_username","ip_country","author_name"}.isdisjoint(item))
        life.update_forum_post(self.db,self.person,self.student,key,{"visibility":"private"})
        with self.assertRaises(ApiError):
            life.get_forum_post(self.db,self.peer,key)
        old = m.StudentLifeForumPost(student_id=1, title="旧帖", category="other", country="德国",
                                     content="仅本人可见", author_username="社区同学", visibility="private")
        self.db.add(old)
        self.db.commit()
        self.assertTrue(life.get_forum_post(self.db, self.person, old.id)["can_edit"])
        changed = life.update_forum_post(self.db,self.person,self.student,old.id,{"title":"编辑旧帖"})
        self.assertEqual(changed["visibility"], "private")
        with self.assertRaises(ApiError):
            life.get_forum_post(self.db, self.peer, old.id)
        self.assertEqual(life.delete_forum_post(self.db,self.person,old.id)["status"], "deleted")
        life.delete_forum_post(self.db,self.person,key)
        with self.assertRaises(ApiError):
            life.get_forum_post(self.db,self.peer,key)
        with self.assertRaises(ApiError):
            life.get_forum_post(self.db,self.person,key)

    def test_report_outcome(self):
        with patch.object(life.settings,"forum_moderation_ready",True):
            key = self.post("public")["id"]
        body = dict(target_type="post", target_id=key, action="report", reason="垃圾")
        report = life.community_action(self.db, self.peer, body)["id"]
        self.assertFalse(life.action_history(self.db, self.student))
        life.review_action(self.db, self.manager, report, dict(outcome="hidden", result="已隐藏"))
        self.assertEqual(life.list_forum_posts(self.db, self.peer)["total"], 0)
        self.assertEqual(life.action_history(self.db, self.other)[0]["status"], "hidden")

    def test_report_block(self):
        with patch.object(life.settings,"forum_moderation_ready",True):
            key=self.post("public")["id"]
        obj=dict(target_type="post",target_id=key)
        self.assertEqual(life.community_action(self.db,self.peer,dict(**obj,action="report",reason="垃圾"))["status"],"pending")
        life.community_action(self.db,self.peer,dict(**obj,action="block"))
        self.assertEqual(life.list_forum_posts(self.db,self.peer)["total"],0)
        self.assertFalse(life.recommend_forum_posts(self.db,self.peer))
        with self.assertRaises(ApiError):
            life.get_forum_post(self.db,self.peer,key)

    def test_paths(self):
        for country in ["德国","新加坡"]:
            self.db.add(m.CourseProject(project_name=country+"硕士",target_audience="本科应届毕业生"))
        self.db.commit()
        self.assertFalse(planning.recommend_projects(self.db,self.person)["items"])
        for country,n in [("德国",1),("新加坡",1),("加拿大",0)]:
            result=planning.recommend_projects(self.db,self.person,country=country,current_degree="本科",stage="应届",target_degree="硕士")
            self.assertEqual(len(result["items"]),n)
        self.assertFalse(self.sent)

    def test_referral(self):
        with self.assertRaises(ApiError):
            planning.create_referral(self.db,self.student,dict(referee_contact="test"))
        a,b=[planning.create_referral(self.db,self.student,{}) for _ in range(2)]
        for _ in range(2):
            result=planning.respond_referral(self.db,self.other,a["referral_code"],True)
            self.assertEqual(result["status"],"registered")
        with self.assertRaises(ApiError):
            planning.respond_referral(self.db,self.other,b["referral_code"],True)
        r=planning.update_referral_status(self.db,self.manager,a["id"],dict(status="enrolled"))
        self.assertEqual(r["reward_status"],"none")
        self.assertNotIn("referee_discount_code",r)
        self.assertEqual(planning.respond_referral(self.db,self.other,a["referral_code"],False)["status"],"cancelled")
