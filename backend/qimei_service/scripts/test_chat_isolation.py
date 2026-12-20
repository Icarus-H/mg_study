"""A4 身份、会话和 Dify 隔离回归。只使用内存数据，不请求真实平台。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import Integer, MetaData, create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from db import Base
from deps import AuthUser, get_current_user
from exceptions import ApiError
from models import StudentChatMessage, StudentChatSession, StudentInfo, SysUser
from routers import chat
from security import create_token
from services import chat_service


def request(**headers):
    return Request({"type": "http", "headers": [
        (k.lower().replace("_", "-").encode(), v.encode()) for k, v in headers.items()
    ]})


class IsolationTest(unittest.TestCase):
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
        self.user = AuthUser(11, "one", "One", "student", "student", "student")
        self.db.add_all([
            SysUser(id=11, username="one", real_name="One", user_type="student"),
            SysUser(id=12, username="two", real_name="Two", user_type="student"),
            StudentInfo(id=1, user_id=11, student_no="A"),
            StudentInfo(id=2, user_id=12, student_no="B"),
            StudentChatSession(id=101, student_id=1),
            StudentChatSession(id=102, student_id=2),
            StudentChatSession(id=103, student_id=1, status="closed"),
            StudentChatMessage(id=1, student_id=1, session_id=101, role="assistant", content="own"),
            StudentChatMessage(id=2, student_id=2, session_id=101, role="assistant", content="wrong"),
        ])
        self.db.commit()
        demo = patch.object(settings, "dev_login_enabled", True)
        demo.start()
        self.addCleanup(demo.stop)

    def test_message_history_checks_both_owners(self):
        data = chat_service.get_messages(self.db, self.user, 101)
        self.assertEqual([m["content"] for m in data["messages"]], ["own"])

    def test_feedback_checks_session_owner(self):
        other = AuthUser(12, "two", "Two", "student", "student", "student")
        with self.assertRaises(ApiError):
            chat_service.submit_feedback(self.db, other, 2, 1)

    def test_denial_precedes_translation_and_location(self):
        with patch.object(chat_service.language_service, "normalize_input", return_value="hello") as translate, \
                patch.object(chat_service.life_service, "resolve_ip_country") as locate:
            with self.assertRaises(ApiError):
                chat.send_message(chat.ChatRequest(content="Hello", session_id=102),
                                  request(), self.user, self.db)
            translate.assert_not_called()
            locate.assert_not_called()

    def test_closed_session_not_reopened(self):
        with patch.object(chat_service.language_service, "normalize_input", side_effect=AssertionError):
            with self.assertRaises(ApiError):
                chat_service.handle_chat(self.db, self.user, content="test", session_id=103)

    def test_conflicting_sources_rejected(self):
        with self.assertRaises(ApiError):
            get_current_user(request(authorization="Bearer " + create_token(11),
                                     x_session_token="test-session"), self.db)

    def test_header_is_not_authentication(self):
        with self.assertRaises(ApiError):
            get_current_user(request(x_user_id="11"), self.db)

    def test_disabled_account_and_closed_demo(self):
        req = request(authorization="Bearer " + create_token(11))
        self.assertEqual(get_current_user(req, self.db).id, 11)
        with patch.object(settings, "dev_login_enabled", False), self.assertRaises(ApiError):
            get_current_user(req, self.db)
        self.db.get(SysUser, 11).status = "disabled"
        self.db.commit()
        with self.assertRaises(ApiError):
            get_current_user(req, self.db)

    def test_shared_identity_must_match_local_record(self):
        context = {"valid": True, "authorized": True, "identity": {
            "user_id": 11, "student_id": 1, "user_type": "student", "role_code": "student",
        }}
        client = SimpleNamespace(verify_context=lambda *_: context)
        req = request(x_session_token="test-session")
        with patch.dict(sys.modules, {"shared.auth_client": client}), patch.object(settings, "shared_auth_enabled", True):
            self.assertEqual(get_current_user(req, self.db).id, 11)
            for fields in ({"student_id": 2}, {"user_id": 999}, {"user_type": "employee"}):
                with self.subTest(fields=fields), patch.dict(context["identity"], fields), self.assertRaises(ApiError):
                    get_current_user(req, self.db)
            for flags in ({"valid": False}, {"authorized": False}, {"demo_enabled": True}):
                with self.subTest(flags=flags), patch.dict(context, flags), self.assertRaises(ApiError):
                    get_current_user(req, self.db)

    def test_expired_token(self):
        with self.assertRaises(ApiError):
            get_current_user(request(authorization="Bearer " + create_token(11, -1)), self.db)

    def test_dify_fail_closed_without_demo(self):
        from services import dify_service
        with patch.object(settings, "dify_demo_enabled", False), self.assertRaises(ApiError):
            dify_service.issue(self.db, self.user, 9999999999)

    def test_dify_binding_expiry_ownership_and_reuse(self):
        from services import dify_service
        from secrets import token_hex
        key = token_hex(32)
        with patch.multiple(settings, dify_demo_enabled=True, mock_base_services=True, dify_api_key=key), \
                patch.object(dify_service.time, "time", return_value=1000) as clock, \
                patch.object(chat_service, "handle_chat", return_value={"reply": "ok", "session_id": 101}) as handle:
            code = dify_service.issue(self.db, self.user, 1800)["binding_code"]
            args = (self.db, "Bearer " + key, code, "user-a", "conversation-a", "test")
            with self.assertRaises(ApiError):
                dify_service.send(self.db, "Bearer invalid", *args[2:])
            self.assertEqual(dify_service.send(*args), {"reply": "ok"})
            self.assertIsNone(handle.call_args.kwargs["session_id"])
            self.assertIsNone(handle.call_args.kwargs.get("language"))
            self.assertEqual(dify_service.send(*args, language="de"), {"reply": "ok"})
            self.assertEqual(handle.call_args.kwargs["language"], "de")
            dify_service.send(*args)
            self.assertEqual(handle.call_args.kwargs["session_id"], 101)
            for uid, cid in [("user-b", "conversation-a"), ("user-a", "conversation-b")]:
                with self.assertRaises(ApiError):
                    dify_service.send(*args[:3], uid, cid, "test")
            code_b = dify_service.issue(self.db, self.user, 1800)["binding_code"]
            with self.assertRaises(ApiError):
                dify_service.send(*args[:2], code_b, *args[3:])
            clock.return_value = 1150
            with self.assertRaises(ApiError):
                dify_service.send(*args[:2], code_b, "user-b", "conversation-b", "test")
            clock.return_value = 1801
            with self.assertRaises(ApiError):
                dify_service.send(*args)
            self.assertEqual(handle.call_count, 3)

    def test_auth_unavailable_never_uses_forwarded_user(self):
        req = request(x_session_token="test-session", x_user_id="11")
        with patch.object(settings, "shared_auth_enabled", True), \
                patch.dict(sys.modules, {"shared.auth_client": None}), self.assertRaises(ApiError) as result:
            get_current_user(req, self.db)
        self.assertEqual(result.exception.http_status, 503)

    def test_gateway_id_must_agree_with_verified_user(self):
        req = request(authorization="Bearer " + create_token(11), x_user_id="12")
        with self.assertRaises(ApiError):
            get_current_user(req, self.db)

    def test_concurrent_turn_is_rejected(self):
        from services import dify_service
        from secrets import token_hex
        key = token_hex(32)
        with patch.multiple(settings, dify_demo_enabled=True, mock_base_services=True, dify_api_key=key):
            code = dify_service.issue(self.db, self.user, 9999999999)["binding_code"]
            args = (self.db, "Bearer " + key, code, "demo-user", "concurrent", "test")
            def during_turn(*unused, **kwargs):
                with self.assertRaises(ApiError) as error:
                    dify_service.send(*args)
                self.assertEqual(error.exception.http_status, 409)
                return {"session_id": 101, "reply": "ok"}
            with patch.object(chat_service, "handle_chat", side_effect=during_turn):
                self.assertEqual(dify_service.send(*args), {"reply": "ok"})

    def test_dify_exports_match_without_fixed_student(self):
        local = (ROOT / "dify/qimei_assistant.yml").read_text(encoding="utf-8")
        self.assertEqual(local, (ROOT.parents[1] / "dify/qimei/qimei_assistant.yml").read_text(encoding="utf-8"))
        self.assertFalse("QIMEI_API_TOKEN" in local)
        self.assertIn("conversation_id", local)
        self.assertIn("user_id", local)
        self.assertNotIn("variable: student_id", local)
        # 第二模型审核：解析回复后调用 EX-01 独立审计工作流，仅审计通过时返回候选回复。
        self.assertIn("1734431100006", local)
        self.assertIn("1734431100007", local)
        self.assertIn("title: 调用 EX-01 审计", local)
        self.assertIn("title: 解析 EX-01 审计结果", local)
        self.assertIn("env.EX01_API_BASE", local)
        self.assertIn("env.EX01_API_KEY", local)
        self.assertIn("{{#1734431100007.reply#}}", local)
        self.assertNotIn("{{#1734431100006.text#}}", local)
        self.assertIn("FALLBACKS", local)
        self.assertIn("(think|thinking)", local)
        self.assertIn("re.sub", local)
        # 输入后先检索 Dify 公开知识库（业务政策 + 客服 FAQ），禁止接入内部员工制度库。
        self.assertIn("type: knowledge-retrieval", local)
        self.assertIn("390d2ffc-bfe1-4971-83c2-0b8bf988ed25", local)
        self.assertIn("e26031b6-77e3-4405-91d0-95128595bfde", local)
        self.assertNotIn("31a7b99a-0db6-4974-89d7-530435b6f515", local)
        self.assertIn("1734431100008", local)
        self.assertIn("result", local)
        self.assertNotIn("type: llm", local)


if __name__ == "__main__":
    unittest.main()
