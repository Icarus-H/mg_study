"""俊杰 M0-04 独立审计客户端契约测试（真实 HTTP 出站用 MockTransport 验证）。"""
from __future__ import annotations

import json

import httpx
import pytest

from backend.zenan_service.config import Settings
from backend.zenan_service.schemas.audit import AuditRequest
from backend.zenan_service.services.audit_service import AuditService
from backend.zenan_service.services.junjie_audit_client import JunjieAuditClient

AUDIT_URL = "http://junjie.test/api/junjie/audit/check"


def _settings(**overrides) -> Settings:
    values = dict(
        mock_base_services=False,
        auth_required=False,
        junjie_audit_url=AUDIT_URL,
        audit_model_name="deepseek-v4-pro",
        audit_confidence_threshold=0.85,
    )
    values.update(overrides)
    return Settings(**values)


def _inputs() -> dict[str, str]:
    return {
        "module_name": "M1_profile",
        "action_type": "db_write",
        "target_table": "customer_profile",
        "target_id": "42",
        "operator_id": "7",
        "primary_model": "qwen-plus",
        "audit_model": "deepseek-v4-pro",
        "payload_json": json.dumps({"after": {"status": "active"}}, ensure_ascii=False),
        "request_id": "req-001",
        "keywords": "保录取,内部价格",
        "context_text": "上下文（已脱敏）",
        "rule_version": "audit_system_v2",
        "confidence_threshold": "0.85",
    }


def _client(handler) -> JunjieAuditClient:
    return JunjieAuditClient(_settings(), httpx.Client(transport=httpx.MockTransport(handler)))


def _approved(**overrides) -> dict:
    data = {
        "audit_status": "approved",
        "decision": "approved",
        "audit_log_id": 88,
        "audit_model": "deepseek-v4-review",
        "risk_level": "low",
        "confidence": 0.97,
        "reason": "独立审计通过",
    }
    data.update(overrides)
    return {"code": 0, "message": "ok", "data": data}


def test_successful_approval_sends_documented_event_and_returns_real_log_id():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=_approved())

    result = _client(handler).evaluate(_inputs(), timeout=3.5)
    assert len(requests) == 1
    sent = requests[0]
    assert str(sent.url) == AUDIT_URL
    assert sent.method == "POST"
    assert sent.headers["content-type"].startswith("application/json")
    event = json.loads(sent.content)
    assert event == {
        "module_name": "M1_profile",
        "action_type": "db_write",
        "target_table": "customer_profile",
        "target_id": 42,
        "operator_id": 7,
        "primary_model": "qwen-plus",
        "payload": {"after": {"status": "active"}},
        "request_id": "req-001",
        "keywords": ["保录取", "内部价格"],
        "context_text": "上下文（已脱敏）",
        "rule_version": "audit_system_v2",
        "confidence_threshold": 0.85,
    }
    assert result.error is None
    assert result.audit_status == "approved"
    assert result.decision == "approved"
    assert result.audit_log_id == 88
    assert result.audit_model == "deepseek-v4-review"
    assert result.confidence == 0.97


def test_actual_junjie_public_success_shape_without_confidence_is_accepted():
    """Lock the response emitted by backend/junjie_service' _public_data on origin/dev."""
    body = {
        "code": 0,
        "message": "独立审计通过",
        "data": {
            "audit_log_id": 901,
            "audit_status": "approved",
            "audit_model": "deepseek-v4-flash",
            "audit_reason": "独立审计通过",
            "risk_level": "low",
            "workflow_run_id": "wf-actual-001",
        },
    }
    result = _client(lambda _request: httpx.Response(200, json=body)).evaluate(
        _inputs(), timeout=1
    )
    assert result.error is None
    assert result.audit_status == "approved"
    assert result.decision == "approved"
    assert result.audit_log_id == 901
    assert result.audit_model == "deepseek-v4-flash"
    assert result.reason == "独立审计通过"
    assert result.risk_level == "low"
    assert result.confidence == 1.0


@pytest.mark.parametrize("audit_log_id", [None, 0, -1, True, "abc"])
def test_approved_without_real_positive_log_id_is_an_error(audit_log_id):
    result = _client(
        lambda _request: httpx.Response(200, json=_approved(audit_log_id=audit_log_id))
    ).evaluate(_inputs(), timeout=1)
    assert result.error == "audit_log_missing"
    assert result.audit_status != "approved"


def test_approved_without_remote_audit_model_is_an_error():
    result = _client(
        lambda _request: httpx.Response(200, json=_approved(audit_model=""))
    ).evaluate(_inputs(), timeout=1)
    assert result.error == "audit_model_missing"
    assert result.audit_log_id == 88
    assert result.audit_status != "approved"


def test_rejected_response_is_preserved_with_remote_reason_and_log_id():
    body = {
        "code": 4003,
        "message": "审计模型驳回",
        "data": {
            "audit_status": "rejected",
            "decision": "rejected",
            "audit_log_id": 655,
            "audit_model": "deepseek-v4-review",
            "risk_level": "high",
            "audit_reason": "承诺保录取",
            "violations": ["FORBIDDEN_PROMISE"],
            "suggested_fix": "删除承诺性话术",
            "confidence": 0.99,
        },
    }
    result = _client(lambda _request: httpx.Response(200, json=body)).evaluate(_inputs(), 1)
    assert result.error is None
    assert result.audit_status == "rejected"
    assert result.decision == "rejected"
    assert result.audit_log_id == 655
    assert result.reason == "承诺保录取"
    assert result.violations == ["FORBIDDEN_PROMISE"]
    assert result.risk_level == "high"


def test_service_token_is_sent_only_when_configured():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-audit-token"))
        return httpx.Response(200, json=_approved())

    without = JunjieAuditClient(_settings(), httpx.Client(transport=httpx.MockTransport(handler)))
    assert without.evaluate(_inputs(), 1).audit_status == "approved"
    with_token = JunjieAuditClient(
        _settings(junjie_audit_token="test-audit-secret"),
        httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert with_token.evaluate(_inputs(), 1).audit_status == "approved"
    assert seen == [None, "test-audit-secret"]


def test_junjie_http_403_pending_is_preserved_as_pending():
    body = {
        "code": 4003,
        "message": "独立审计待定，未放行",
        "data": {
            "audit_status": "pending",
            "audit_log_id": 777,
            "audit_model": "deepseek-v4-review",
            "audit_reason": "证据不足，待人工复核",
            "violated_rules": ["NEEDS_HUMAN"],
        },
    }
    result = _client(lambda _request: httpx.Response(403, json=body)).evaluate(_inputs(), 1)
    assert result.error is None
    assert result.audit_status == "pending"
    assert result.audit_log_id == 777
    assert result.audit_model == "deepseek-v4-review"
    assert result.violations == ["NEEDS_HUMAN"]


def test_junjie_http_403_without_data_is_blocked_as_error():
    body = {"code": 4003, "message": "审计服务调用凭证无效", "data": None}
    result = _client(lambda _request: httpx.Response(403, json=body)).evaluate(_inputs(), 1)
    assert result.error == "remote_code_4003"
    assert result.audit_status not in ("approved", "pending")


def test_pending_response_is_never_upgraded_locally():
    body = _approved(audit_status="needs_human", decision="needs_human", audit_log_id=555)
    result = _client(lambda _request: httpx.Response(200, json=body)).evaluate(_inputs(), 1)
    assert result.error is None
    assert result.audit_status == "pending"
    assert result.audit_log_id == 555


def test_non_json_response_is_bad_response():
    result = _client(
        lambda _request: httpx.Response(502, text="<html>bad gateway</html>")
    ).evaluate(_inputs(), 1)
    assert result.error == "bad_response"


def test_remote_error_code_is_failure():
    body = {"code": 5000, "message": "审计内部错误", "data": None}
    result = _client(lambda _request: httpx.Response(200, json=body)).evaluate(_inputs(), 1)
    assert result.error == "remote_code_5000"
    assert "审计内部错误" in result.error_message


def test_http_500_is_failure_even_if_body_claims_approved():
    result = _client(lambda _request: httpx.Response(500, json=_approved())).evaluate(_inputs(), 1)
    assert result.error == "http_500"


def test_network_timeout_is_failure():
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow audit", request=request)

    result = _client(timeout).evaluate(_inputs(), 1)
    assert result.error == "timeout"


def test_missing_audit_url_is_not_configured():
    client = JunjieAuditClient(_settings(junjie_audit_url=""))
    result = client.evaluate(_inputs(), 1)
    assert result.error == "not_configured"


def _audit_request() -> AuditRequest:
    return AuditRequest(
        module_name="M1_profile",
        operator_id=7,
        action_type="db_write",
        target_table="customer_profile",
        target_id=42,
        primary_model="qwen-plus",
        payload={"after": {"status": "active"}},
    )


def test_formal_service_approved_with_remote_log_id_passes():
    client = _client(lambda _request: httpx.Response(200, json=_approved()))
    outcome = AuditService(_settings(), client).evaluate(_audit_request())
    assert outcome.code == 0
    assert outcome.data.audit_status == "approved"
    assert outcome.data.audit_log_id == 88
    assert outcome.data.audit_model == "deepseek-v4-review"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json=_approved()),
        httpx.Response(200, json=_approved(audit_log_id=None)),
        httpx.Response(200, json=_approved(audit_model="")),
        httpx.Response(200, json={"code": 0, "message": "ok", "data": {"audit_status": "approved", "decision": "approved"}}),
    ],
)
def test_formal_service_blocks_remote_approval_without_real_trace(response):
    client = _client(lambda request: response)
    outcome = AuditService(_settings(), client).evaluate(_audit_request())
    assert outcome.code == 5000
    assert outcome.data.audit_status == "pending"
    assert outcome.data.audit_log_id is None or outcome.data.audit_status != "approved"


def test_formal_service_data_none_is_pending_and_never_approved():
    client = _client(lambda _request: httpx.Response(200, json={"code": 0, "message": "ok", "data": None}))
    outcome = AuditService(_settings(), client).evaluate(_audit_request())
    assert outcome.code in (0, 5000)
    assert outcome.data.audit_status == "pending"
    assert outcome.data.audit_log_id is None


def test_formal_service_blocks_remote_model_same_as_primary():
    client = _client(lambda _request: httpx.Response(200, json=_approved(audit_model="qwen-plus")))
    outcome = AuditService(_settings(), client).evaluate(_audit_request())
    assert outcome.code == 4003
    assert outcome.data.audit_status == "rejected"
    assert "AUDIT_MODEL_SAME_AS_PRIMARY" in outcome.data.violations
