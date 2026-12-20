"""仅使用项目的内存夹具与合成身份。"""
import unittest
from unittest.mock import patch
import test_assistant_boundaries as base
import test_forum_chat as forum
from services import agent_tools_service as tools, chat_service as chat, life_service as life
from exceptions import ApiError


class Tools(unittest.TestCase):
    def setUp(self):
        self.case = base.AssistantTest()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_calculation(self):
        for text, answer in [("1+2等于多少", 3), ("三加五", 8), ("十减四", 6),
                             ("六乘七", 42), ("八除以二", 4), ("３＋５", 8),
                             ("（２×６）", 12), ("１２乘３是多少？", 36), ("2x3=?", 6),
                             ("算一下100的20%", 20), ("请问12加8等于几", 20),
                             ("一百二十三加十七", 140), ("20减5再乘2", None)]:
            with self.subTest(text=text):
                r = self.case.ask(text)
                self.assertEqual(r["data"].get("result"), answer)
                if answer is not None:
                    self.assertEqual(r["intent"], "agent_calc")
        for text in ["2024-02-29", "2024/02/30", "学号A12", "学号023", "2024年2月29日", "1+2和3+4"]:
            self.assertNotEqual(tools.detect_tool(text), "calc")
        self.assertEqual(tools.detect_tool("10公里等于多少英里"), "convert")

    def test_tool_routing(self):
        for text, tool in [("深圳明天会不会下雨", "weather"), ("深圳今天几度", "weather"),
                           ("深圳几点下雨", "weather"), ("伦敦现在几点", "time"),
                           ("10公里换算成英里", "convert")]:
            with self.subTest(text=text):
                self.assertEqual(self.case.ask(text)["data"].get("tool"), tool)

    def test_weather_opt_in(self):
        with patch.multiple(tools.settings, mock_base_services=True, weather_enabled=True), \
                patch.object(tools, "_http_json", return_value={"current":{"time":"2026-01-01T09:00","temperature_2m":11}}) as fetch:
            with patch.object(tools.settings, "demo_weather_enabled", True, create=True):
                r = self.case.ask("深圳的天气怎么样")
                self.assertTrue(r["data"]["available"])
                self.assertNotIn("深圳", fetch.call_args.args[0])
                fetch.reset_mock()
                self.case.ask("天气")
                fetch.assert_not_called()
            with patch.object(tools.settings, "demo_weather_enabled", False, create=True):
                self.assertFalse(self.case.ask("深圳的天气怎么样")["data"]["available"])
                fetch.assert_not_called()

    def test_no_duplicate(self):
        r = self.case.ask("我很焦虑")
        self.assertLessEqual(r["reply"].count("发生了什么"), 1)
        self.assertTrue(r["suggestions"])
        self.assertNotIn("suggestions", r["data"])
        self.assertFalse(any(x in r["reply"] for x in r["suggestions"]))
        self.assertEqual(chat._unique_suggestions("建议每天复习。",
                         ["建议每天复习", "建议每天复习30分钟。","建议每天复习30分钟！"]), ["建议每天复习30分钟。"])

    def test_safety_precedes_math(self):
        self.assertTrue(self.case.ask("我要退费，1+2等于多少")["risk"]["triggered"])
        self.assertTrue(self.case.ask("我想自杀，深圳的天气")["risk"]["triggered"])

    def test_circle_chat(self):
        import models as m
        db = self.case.db
        for i,scope in enumerate(("private","public"),1):
            db.add(m.StudentLifeForumPost(id=i,student_id=2,title="同学经验"+str(i),
                   category="other",country="德国",content="示例",visibility=scope,author_username="同学"))
        db.commit()
        for text in ("推荐德国留学圈的帖子","看看德国社区","推荐德国同学的帖子"):
            with self.subTest(text=text):
                r = self.case.ask(text)
                self.assertEqual([p["id"] for p in r["data"].get("forum_recommendations",[])],[2])
                self.assertNotIn("同学经验2",r["reply"])
                self.assertNotIn("同学经验1",str(r))
        self.assertIn("自行", self.case.ask("请帮我发帖")["reply"])
        self.assertEqual(db.query(m.StudentLifeForumPost).count(), 2)


class Circle(unittest.TestCase):
    def setUp(self):
        self.fx = forum.ForumChat()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.db, self.a, self.b, self.c = self.fx.db, self.fx.a, self.fx.b, self.fx.c
        self.data = dict(title="柏林公交", category="other", country="德国", content="车票", visibility="public")

    def post(self, **changes):
        return life.create_forum_post(self.db, self.a, self.fx.student, dict(self.data, **changes), "未知")

    def test_privacy(self):
        key = self.post(visibility="private")["id"]
        with self.assertRaises(ApiError):
            life.get_forum_post(self.db, self.b, key)
        with self.assertRaises(ApiError):
            life.create_forum_reply(self.db, self.b, self.fx.student, key, "回复", "未知")
        with self.assertRaises(ApiError):
            life.contact_author(self.db, self.b, "post", key)
        self.assertFalse(life.list_forum_posts(self.db,self.b,keyword="车票")["items"])
        self.assertFalse(life.recommend_forum_posts(self.db,self.b,country="德国"))
        updated = life.update_forum_post(self.db,self.a,self.fx.student,key,dict(title="改标题"))
        self.assertEqual(updated["visibility"], "private")
        with patch.object(life.settings, "forum_moderation_ready", False):
            self.assertFalse(life.list_forum_posts(self.db,self.a)["public_ready"])
            with self.assertRaises(ApiError):
                life.update_forum_post(self.db,self.a,self.fx.student,key,dict(visibility="public"))
        with self.assertRaises(ApiError):
            self.post(visibility="friends")

    def test_public(self):
        key=self.post()["id"]
        self.assertEqual(len(life.list_forum_posts(self.db,self.b,country="德国",category="other",keyword="车票")["items"]),1)
        self.assertFalse(life.list_forum_posts(self.db,self.b,country="美国")["items"])
        self.assertTrue(life.recommend_forum_posts(self.db,self.b,country="德国"))
        for op in (lambda:life.delete_forum_post(self.db,self.b,key),
                   lambda:life.update_forum_post(self.db,self.b,self.fx.student,key,dict(title="无权"))):
            with self.assertRaises(ApiError):
                op()
        rep=life.create_forum_reply(self.db,self.b,self.fx.student,key,"怎么买","未知")
        self.assertEqual(life.contact_author(self.db,self.c,"reply",rep["id"]),self.b.id)
        profile = life.author_profile(self.db, self.c, "reply", rep["id"])
        self.assertEqual(set(profile), {"nickname", "post_count", "chat"})
        self.assertEqual(profile["post_count"], 0)
        view=life.get_forum_post(self.db,self.a,key)
        self.assertFalse(view["replies"][0]["can_delete"])
        with self.assertRaises(ApiError):
            life.delete_forum_reply(self.db,self.a,rep["id"])
        with self.assertRaises(ApiError):
            life.update_forum_reply(self.db,self.a,rep["id"],"改")
        self.assertEqual(life.update_forum_reply(self.db,self.b,rep["id"],"改")["content"],"改")
        life.delete_forum_reply(self.db,self.b,rep["id"])
        self.assertFalse(life.get_forum_post(self.db,self.a,key)["replies"])
