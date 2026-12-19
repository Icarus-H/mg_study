"""仅合成学生与临时归档目录。"""
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_notification_delivery as fixture
from sqlalchemy import select
from exceptions import ApiError
import models as m
from services import life_service as life, forum_chat as chat


class ForumChat(unittest.TestCase):
    session = fixture.DeliveryTest.session
    transport = fixture.DeliveryTest.transport

    def setUp(self):
        fixture.DeliveryTest.setUp(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        ctx = patch.multiple(life.settings, private_chat_dir=folder.name, forum_moderation_ready=True)
        ctx.start()
        self.addCleanup(ctx.stop)
        for i in (2, 3):
            self.db.add_all([m.SysUser(id=i, username=f"u{i}", real_name="test", user_type="student"),
                             m.StudentInfo(id=i, user_id=i, student_no=f"S{i}")])
        self.db.commit()
        self.a, self.b, self.c = [self.db.get(m.StudentInfo, i) for i in (1, 2, 3)]

    def send(self, sender, receiver, content="你好"):
        user = fixture.AuthUser(sender.id, f"u{sender.id}", "S", "student", "student", "student")
        return life.send_private_message(self.db, sender, user, receiver.id, content)["message"]

    def test_default_closed_and_reopen(self):
        self.assertTrue(chat.preferences(self.db, 2)["enabled"])
        first = self.send(self.a, self.b)
        chat.save(self.db, 2, {"enabled": False})
        with self.assertRaisesRegex(ApiError, "该学生未开放聊天对话"):
            self.send(self.a, self.b)
        history = life.get_private_messages(self.db, self.a, 2)
        self.assertFalse(history["peer"]["can_send"])
        self.assertEqual([m["id"] for m in history["items"]], [first["id"]])
        self.assertEqual(len(next(self.folder.glob("*.jsonl")).read_text("utf8").splitlines()), 1)
        chat.save(self.db, 2, {"enabled": True})
        self.send(self.a, self.b)

    def test_one_request_until_reply_even_after_read_and_unblock(self):
        chat.save(self.db, 2, {"anti_harassment": True})
        first = self.send(self.a, self.b, "验证码")
        self.assertEqual(life.list_private_conversations(self.db, self.b)[0]["unread_count"], 1)
        chat.mark_read(self.db, 2, 1, first["id"])
        self.assertEqual(life.list_private_conversations(self.db, self.b)[0]["unread_count"], 0)
        chat.block(self.db, 2, 1, True)
        chat.block(self.db, 2, 1, False)
        with self.assertRaisesRegex(ApiError, "等待对方回复"):
            self.send(self.a, self.b)
        self.send(self.c, self.b)
        self.send(self.b, self.a)
        self.send(self.a, self.b)
        self.send(self.a, self.b)
        self.assertEqual(len(life.get_private_messages(self.db, self.b, 1)["sensitive_alerts"]), 1)

    def test_block_is_symmetric_and_unblock_only_own(self):
        self.send(self.a, self.b)
        for _ in range(2):
            chat.block(self.db, 1, 2, True)
        self.assertEqual(len(chat.block_list(self.db, 1)), 1)
        self.assertFalse(chat.block_list(self.db, 2))
        for me, peer in ((self.a, self.b), (self.b, self.a)):
            self.assertFalse(life.list_private_conversations(self.db, me))
            with self.assertRaises(ApiError):
                self.send(me, peer)
            with self.assertRaises(ApiError):
                life.get_private_messages(self.db, me, peer.id)
        chat.block(self.db, 2, 1, True)
        chat.block(self.db, 1, 2, False)
        with self.assertRaises(ApiError):
            self.send(self.a, self.b)
        chat.block(self.db, 2, 1, False)
        self.send(self.a, self.b)

    def test_presence_visibility_and_timeout(self):
        current = datetime(2026, 12, 1)
        for visible, age, expected in ((False, 0, "hidden"), (True, None, "offline"),
                                      (True, -1, "offline"), (True, 90, "offline"),
                                      (True, 89, "online"), (True, 0, "online")):
            last = None if age is None else current - timedelta(seconds=age)
            self.assertEqual(chat.presence(visible, last, current), expected)
        self.send(self.a, self.b)
        with patch.object(chat, "now", return_value=current.replace(microsecond=950000)):
            chat.heartbeat(self.db, 2, True)
        self.assertEqual(self.db.get(m.StudentForumChatSetting, 2).last_seen, current)
        chat.heartbeat(self.db, 2, True)
        def status():
            return life.get_private_messages(self.db, self.a, 2)["peer"]["presence"]
        self.assertEqual(status(), "hidden")
        self.send(self.b, self.a)
        self.assertEqual(status(), "online")
        chat.heartbeat(self.db, 2, False)
        self.assertEqual(status(), "offline")
        chat.save(self.db, 2, {"show_online": False})
        chat.heartbeat(self.db, 2, True)
        self.assertEqual(status(), "hidden")

    def test_read_cursor_scope_paging_and_inactive_user(self):
        first = self.send(self.a, self.b)
        last = self.send(self.a, self.b)
        newer = self.send(self.c, self.b)
        with self.assertRaises(ApiError):
            chat.mark_read(self.db, 2, 1, newer["id"])
        with self.assertRaises(ApiError):
            chat.mark_read(self.db, 1, 2, first["id"])
        chat.mark_read(self.db, 2, 1, last["id"])
        self.assertEqual(chat.mark_read(self.db, 2, 1, first["id"])["read_through_id"], last["id"])
        page = life.get_private_messages(self.db, self.b, 1, limit=1)
        self.assertEqual(page["items"][0]["id"], last["id"])
        self.assertTrue(page["has_more"])
        self.assertEqual(life.get_private_messages(self.db, self.b, 1, before_id=last["id"])["items"][0]["id"], first["id"])
        self.b.status = "inactive"
        self.db.commit()
        with self.assertRaises(ApiError):
            self.send(self.a, self.b)
        with self.assertRaises(ApiError):
            chat.block(self.db, 1, 1, True)
        self.assertEqual(len(self.db.scalars(select(m.StudentForumPrivateMessage)).all()), 3)

    def test_post_block_and_private_unblock_share_same_record(self):
        post = life.create_forum_post(self.db, self.a, self.student,
            {"country": "德国", "title": "示例", "category": "other", "content": "正文"}, None)
        self.assertEqual(post["status"], "open")
        peer = life.contact_author(self.db, self.b, "post", post["id"])
        self.assertEqual(peer, self.a.id)
        life.community_action(self.db, self.b, {"action": "block", "target_type": "post", "target_id": post["id"]})
        with self.assertRaises(ApiError):
            self.send(self.a, self.b)
        chat.block(self.db, self.b.id, peer, False)
        self.send(self.a, self.b)
        removed = life.delete_forum_post(self.db, self.a, post["id"])
        self.assertEqual(removed["status"], "deleted")
        with self.assertRaises(ApiError):
            life.contact_author(self.db, self.b, "post", post["id"])
