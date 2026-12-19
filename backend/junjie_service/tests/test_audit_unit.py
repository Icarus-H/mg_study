"""M0-04 independent audit unit/HTTP tests; no live database or Dify is used."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from pydantic import ValidationError

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from config import Settings  # noqa: E402
from main import app  # noqa: E402
from schemas.audit import AuditCheckRequest  # noqa: E402
from services import audit_service  # noqa: E402
from services.audit_service import AuditError, check_audit, interpret_workflow  # noqa: E402


def make_settings(**overrides) -> Settings:
    values = dict(
        mysql_host="127.0.0.1",
        mysql_port=3306,
        mysql_database="unit_no_db",
        mysql_user="root",
        mysql_password="",
        audit_service_token="unit-audit-token",
        audit_dify_base_url="https://dify.invalid/v1",
        audit_dify_api_key="unit-placeholder-key",
        audit_dify_model="deepseek-v4-flash",
        audit_dify_review_path="/workflows/run",
    )
    values.update(overrides)
    return Settings(**values)


def sample_request(**overrides) -> AuditCheckRequest:
    values = dict(
        module_name="employee_daily_report",
        operator_id=1001,
        action_type="db_write",
        target_table="employee_daily_report",
        target_id=321,
        primary_model="qwen-max",
        payload={
            "raw_content": "联系人手机 13812345678，邮箱 lin.fang@example.com",
            "password": "plain-secret",
            "access_token": "token-value",
        },
        keywords=["保过"],
        context_text="调用方 13987654321 / Bearer abcdefghijklmnop",
        rule_version="v1",
        confidence_threshold=0.85,
    )
    values.update(overrides)
    return AuditCheckRequest(**values)


def approved_outer(status: str = "approved", **inner_overrides) -> dict:
    inner = {
        "audit_status": status,
        "decision": "pass" if status == "approved" else "manual_review",
        "risk_level": "low" if status == "approved" else "medium",
        "reason": "未发现违规承诺，建议按普通流程留痕。" if status == "approved" else "需要人工复核。",
        "violated_rules": [],
        "missing_info": [],
        "suggested_fix": "",
        "confidence": 0.96,
        "threshold": 0.85,
        "raw_valid": True,
        "audit_model": "deepseek-v4-flash",
        "primary_model": "qwen-max",
        "code": 0 if status == "approved" else 4003,
    }
    if "inner_audit_model" in inner_overrides:
        inner_overrides["audit_model"] = inner_overrides.pop("inner_audit_model")
    if "inner_primary_model" in inner_overrides:
        inner_overrides["primary_model"] = inner_overrides.pop("inner_primary_model")
    inner.update(inner_overrides)
    code = 0 if status == "approved" else 4003
    return {
        "workflow_run_id": "run-unit-001",
        "task_id": "task-unit-001",
        "data": {
            "id": "run-unit-001",
            "status": "succeeded",
            "outputs": {
                "audit_model": inner["audit_model"],
                "audit_status": status,
                "code": code,
                "audit_result": json.dumps(inner, ensure_ascii=False),
            },
        },
    }


class FakeCursor:
    def __init__(self, *, insert_error: bool = False, update_error: bool = False) -> None:
        self.insert_error = insert_error
        self.update_error = update_error
        self.lastrowid = 0
        self.rowcount = 0
        self.calls: list[tuple[str, object]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params=None):
        normalized = " ".join(sql.split())
        self.calls.append((normalized, params))
        if normalized.startswith("INSERT INTO ai_audit_log"):
            if self.insert_error:
                raise RuntimeError("db insert unavailable")
            self.lastrowid = 7001
        elif normalized.startswith("UPDATE ai_audit_log"):
            if self.update_error:
                raise RuntimeError("db update unavailable")
            self.rowcount = 1


class AuditServiceTests(unittest.TestCase):
    def test_build_inputs_contains_all_13_fields_and_redacts_before_sending(self):
        settings = make_settings()
        inputs, masked = audit_service.build_inputs(settings, sample_request())
        self.assertEqual(
            set(inputs),
            {
                "module_name", "action_type", "audit_model", "primary_model", "payload_json",
                "operator_id", "target_table", "target_id", "keywords", "context_text",
                "rule_version", "confidence_threshold", "request_id",
            },
        )
        self.assertEqual(inputs["audit_model"], "deepseek-v4-flash")
        self.assertEqual(inputs["confidence_threshold"], "0.85")
        self.assertEqual(inputs["operator_id"], "1001")
        self.assertEqual(inputs["target_id"], "321")
        self.assertTrue(inputs["request_id"].startswith("junjie-audit-"))
        sent = inputs["payload_json"]
        self.assertNotIn("13812345678", sent)
        self.assertNotIn("lin.fang@example.com", sent)
        self.assertNotIn("plain-secret", sent)
        self.assertNotIn("token-value", sent)
        self.assertEqual(masked["password"], "[REDACTED]")
        self.assertEqual(masked["access_token"], "[REDACTED]")
        self.assertNotIn("13987654321", inputs["context_text"])
        self.assertNotIn("abcdefghijklmnop", inputs["context_text"])

    def test_approved_persists_pending_then_approved_and_returns_real_id(self):
        fake = FakeCursor()
        settings = make_settings()
        result = check_audit(
            settings, sample_request(),
            cursor_factory=lambda _: fake,
            workflow_caller=lambda _settings, _inputs: approved_outer(),
        )
        self.assertEqual(result["audit_log_id"], 7001)
        self.assertEqual(result["audit_status"], "approved")
        self.assertEqual(result["audit_model"], "deepseek-v4-flash")
        self.assertIn("未发现违规", result["audit_reason"])
        self.assertEqual(result["workflow_run_id"], "run-unit-001")
        self.assertEqual(len(fake.calls), 2)
        self.assertTrue(fake.calls[0][0].startswith("INSERT INTO ai_audit_log"))
        insert_params = fake.calls[0][1]
        self.assertIn("'pending'", fake.calls[0][0])
        self.assertIsNone(insert_params[6])
        self.assertNotIn("13812345678", insert_params[8])
        self.assertNotIn("plain-secret", insert_params[8])
        self.assertTrue(fake.calls[1][0].startswith("UPDATE ai_audit_log"))
        self.assertEqual(fake.calls[1][1][:3], ("approved", result["audit_reason"], "deepseek-v4-flash"))

    def test_rejected_is_persisted_and_blocked_with_403_4003(self):
        fake = FakeCursor()
        with self.assertRaises(AuditError) as caught:
            check_audit(
                make_settings(), sample_request(),
                cursor_factory=lambda _: fake,
                workflow_caller=lambda _s, _i: approved_outer(status="rejected", risk_level="high", reason="包含保过承诺"),
            )
        self.assertEqual((caught.exception.http_status, caught.exception.code), (403, 4003))
        self.assertEqual(caught.exception.data["audit_status"], "rejected")
        self.assertEqual(caught.exception.data["audit_log_id"], 7001)
        self.assertEqual(fake.calls[1][1][0], "rejected")

    def test_pending_is_persisted_and_blocked_with_403_4003(self):
        fake = FakeCursor()
        with self.assertRaises(AuditError) as caught:
            check_audit(
                make_settings(), sample_request(),
                cursor_factory=lambda _: fake,
                workflow_caller=lambda _s, _i: approved_outer(status="pending", reason="置信度不足"),
            )
        self.assertEqual((caught.exception.http_status, caught.exception.code), (403, 4003))
        self.assertEqual(caught.exception.data["audit_status"], "pending")
        self.assertEqual(fake.calls[1][1][0], "pending")

    def test_same_model_cannot_approve_even_if_workflow_says_approved(self):
        fake = FakeCursor()
        settings = make_settings(audit_dify_model="qwen-max")
        req = sample_request(primary_model="qwen-max")
        with self.assertRaises(AuditError) as caught:
            check_audit(
                settings, req,
                cursor_factory=lambda _: fake,
                workflow_caller=lambda _s, _i: approved_outer(audit_model="qwen-max", primary_model="qwen-max"),
            )
        self.assertEqual((caught.exception.http_status, caught.exception.code), (403, 4003))
        self.assertEqual(caught.exception.data["audit_status"], "pending")
        self.assertIn("与主模型相同", caught.exception.data["audit_reason"])
        self.assertEqual(fake.calls[1][1][0], "pending")

    def test_timeout_persists_pending_and_returns_503_5000(self):
        fake = FakeCursor()
        def timeout(_settings, _inputs):
            raise httpx.ReadTimeout("simulated timeout")
        with self.assertRaises(AuditError) as caught:
            check_audit(make_settings(), sample_request(), cursor_factory=lambda _: fake, workflow_caller=timeout)
        self.assertEqual((caught.exception.http_status, caught.exception.code), (503, 5000))
        self.assertEqual(caught.exception.data["audit_status"], "pending")
        self.assertIn("超时", caught.exception.data["audit_reason"])
        self.assertEqual(fake.calls[1][1][0], "pending")

    def test_network_error_does_not_leak_or_approve(self):
        fake = FakeCursor()
        def offline(_settings, _inputs):
            raise httpx.ConnectError("Bearer super-secret-token should never surface")
        with self.assertRaises(AuditError) as caught:
            check_audit(make_settings(), sample_request(), cursor_factory=lambda _: fake, workflow_caller=offline)
        self.assertEqual((caught.exception.http_status, caught.exception.code), (503, 5000))
        self.assertNotIn("super-secret-token", caught.exception.message + json.dumps(caught.exception.data, ensure_ascii=False))
        self.assertEqual(fake.calls[1][1][0], "pending")

    def test_unconfigured_does_not_call_workflow_and_records_pending(self):
        fake = FakeCursor()
        called = []
        with self.assertRaises(AuditError) as caught:
            check_audit(
                make_settings(audit_dify_api_key=""), sample_request(),
                cursor_factory=lambda _: fake,
                workflow_caller=lambda _s, _i: called.append(True),
            )
        self.assertEqual(called, [])
        self.assertEqual((caught.exception.http_status, caught.exception.code), (503, 5000))
        self.assertEqual(fake.calls[1][1][0], "pending")
        self.assertEqual(caught.exception.data["audit_log_id"], 7001)

    def test_malformed_or_inconsistent_results_fail_closed(self):
        settings = make_settings()
        req = sample_request()
        bad_cases = [
            None,
            {},
            {"data": {"status": "failed", "outputs": {}}},
            approved_outer(audit_model=""),
            approved_outer(inner_audit_model="other-model"),
            approved_outer(inner_primary_model="other-primary"),
            approved_outer(audit_status="rejected"),
            approved_outer(raw_valid=False),
            approved_outer(confidence=0.84),
            approved_outer(confidence=True),
            approved_outer(audit_model="unexpected-model"),
        ]
        for outer in bad_cases:
            with self.subTest(outer=outer):
                decision = interpret_workflow(outer, settings, req)
                self.assertEqual(decision.status, "pending")
                self.assertFalse(decision.available)

    def test_insert_failure_blocks_before_workflow(self):
        fake = FakeCursor(insert_error=True)
        called = []
        with self.assertRaises(AuditError) as caught:
            check_audit(
                make_settings(), sample_request(),
                cursor_factory=lambda _: fake,
                workflow_caller=lambda _s, _i: called.append(True),
            )
        self.assertEqual(called, [])
        self.assertEqual((caught.exception.http_status, caught.exception.code), (503, 5000))
        self.assertEqual(len(fake.calls), 1)

    def test_update_failure_never_returns_approved(self):
        fake = FakeCursor(update_error=True)
        with self.assertRaises(AuditError) as caught:
            check_audit(
                make_settings(), sample_request(),
                cursor_factory=lambda _: fake,
                workflow_caller=lambda _s, _i: approved_outer(),
            )
        self.assertEqual((caught.exception.http_status, caught.exception.code), (500, 5000))
        self.assertIn("落库失败", caught.exception.message)
        self.assertIsNone(caught.exception.data)

    def test_request_validation_rejects_extra_field_and_blank_primary(self):
        with self.assertRaises(ValidationError):
            sample_request(audit_model="caller-cannot-choose")
        with self.assertRaises(ValidationError):
            sample_request(primary_model="   ")
        with self.assertRaises(ValidationError):
            sample_request(action_type="not-in-db-enum")
        self.assertEqual(sample_request(request_id="trace-001").request_id, "trace-001")


class AuditHttpTests(unittest.TestCase):
    def setUp(self):
        self.original_settings = getattr(app.state, "settings", None)
        app.state.settings = make_settings()
        self.client = TestClient(app)
        self.body = sample_request().model_dump()

    def tearDown(self):
        app.state.settings = self.original_settings
        self.client.close()

    def test_missing_or_wrong_service_token_is_rejected_before_audit(self):
        with patch("routers.audit.check_audit") as called:
            for headers in ({}, {"X-Audit-Token": "wrong"}):
                response = self.client.post("/api/junjie/audit/check", json=self.body, headers=headers)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["code"], 4003)
            called.assert_not_called()

    def test_http_approved_envelope(self):
        data = {
            "audit_log_id": 7001, "audit_status": "approved", "audit_model": "deepseek-v4-flash",
            "audit_reason": "通过", "risk_level": "low", "workflow_run_id": "run-unit-001",
        }
        with patch("routers.audit.check_audit", return_value=data):
            response = self.client.post(
                "/api/junjie/audit/check", json=self.body,
                headers={"X-Audit-Token": "unit-audit-token"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"code": 0, "message": "独立审计通过", "data": data})

    def test_http_blocked_and_unavailable_map_to_distinct_statuses(self):
        blocked = AuditError(4003, "独立审计未通过，已阻断", {"audit_status": "rejected"}, 403)
        unavailable = AuditError(5000, "独立审计服务不可用，未放行", {"audit_status": "pending"}, 503)
        for exc, expected_status, expected_code in ((blocked, 403, 4003), (unavailable, 503, 5000)):
            with patch("routers.audit.check_audit", side_effect=exc):
                response = self.client.post(
                    "/api/junjie/audit/check", json=self.body,
                    headers={"X-Audit-Token": "unit-audit-token"},
                )
            self.assertEqual((response.status_code, response.json()["code"]), (expected_status, expected_code))

    def test_http_validation_error_uses_existing_envelope(self):
        bad = dict(self.body)
        bad["unexpected"] = "x"
        response = self.client.post(
            "/api/junjie/audit/check", json=bad,
            headers={"X-Audit-Token": "unit-audit-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["code"], 4001)


if __name__ == "__main__":
    unittest.main()
