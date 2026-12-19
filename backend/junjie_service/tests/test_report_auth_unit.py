"""报告接口统一会话鉴权单元测试（不连接数据库或鉴权服务）。"""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from main import app
from routers import report as report_router
from services.report_permissions import Actor


def actor() -> Actor:
    return Actor(
        id=1,
        real_name="测试管理员",
        user_type="admin",
        role_code="admin",
        role_status=1,
        department="测试部门",
        status="normal",
    )


class ReportActorDependencyTests(unittest.TestCase):
    def test_identity_comes_from_verified_context_not_request_header(self):
        settings = SimpleNamespace()
        context = {"identity": {"user_id": 2, "role_code": "manager"}}
        expected = actor()
        with patch.object(report_router, "verify_context", return_value=context) as verify, patch.object(
            report_router, "require_actor", return_value=expected
        ) as require:
            actual = report_router.get_report_actor(settings=settings, x_session_token="valid-session")
        self.assertIs(actual, expected)
        verify.assert_called_once_with("valid-session", include_profile=False)
        require.assert_called_once_with(settings, 2)

    def test_malformed_verified_context_is_rejected(self):
        for context in ({}, {"identity": None}, {"identity": {}}, {"identity": {"user_id": "2"}}, {"identity": {"user_id": True}}):
            with self.subTest(context=context), patch.object(
                report_router, "verify_context", return_value=context
            ), patch.object(report_router, "require_actor") as require:
                with self.assertRaises(HTTPException) as caught:
                    report_router.get_report_actor(settings=SimpleNamespace(), x_session_token="valid-session")
                self.assertEqual(caught.exception.status_code, 503)
                require.assert_not_called()

    def test_shared_auth_failures_never_reach_account_lookup(self):
        for status in (401, 403, 503):
            with self.subTest(status=status), patch.object(
                report_router, "verify_context", side_effect=HTTPException(status_code=status, detail="拒绝")
            ), patch.object(report_router, "require_actor") as require:
                with self.assertRaises(HTTPException) as caught:
                    report_router.get_report_actor(settings=SimpleNamespace(), x_session_token="token")
                self.assertEqual(caught.exception.status_code, status)
                require.assert_not_called()

    def test_mock_session_uses_identity_from_shared_context(self):
        expected = actor()
        with patch.dict(os.environ, {"MOCK_BASE_SERVICES": "true"}), patch.object(
            report_router, "require_actor", return_value=expected
        ) as require:
            actual = report_router.get_report_actor(settings=SimpleNamespace(), x_session_token="mock_manager")
        self.assertIs(actual, expected)
        require.assert_called_once()
        self.assertEqual(require.call_args.args[1], 2)


class ReportAuthHttpTests(unittest.TestCase):
    def setUp(self):
        self.original_settings = getattr(app.state, "settings", None)
        app.state.settings = SimpleNamespace()
        self.client = TestClient(app)
        self.url = "/api/junjie/report/m5-03-input?report_date=2026-11-08"

    def tearDown(self):
        app.state.settings = self.original_settings
        self.client.close()

    def test_bare_user_id_is_rejected_with_401_envelope(self):
        with patch.dict(os.environ, {"MOCK_BASE_SERVICES": "true"}):
            response = self.client.get(self.url, headers={"X-User-Id": "1"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(set(response.json()), {"code", "message", "data"})
        self.assertIn("登录", response.json()["message"])

    def test_shared_auth_statuses_keep_real_http_status_and_envelope(self):
        for status in (401, 403, 503):
            with self.subTest(status=status), patch.object(
                report_router, "verify_context", side_effect=HTTPException(status_code=status, detail=f"拒绝-{status}")
            ):
                response = self.client.get(self.url, headers={"X-Session-Token": "token"})
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()["message"], f"拒绝-{status}")
                self.assertEqual(set(response.json()), {"code", "message", "data"})


if __name__ == "__main__":
    unittest.main()
