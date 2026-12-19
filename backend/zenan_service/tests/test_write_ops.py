"""M3-12 写操作安全测试：预案 / 确认 / 审计 / 权限 / 幂等 / 并发冲突 / 补偿。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import CrmLead, WriteOperationLog
from backend.zenan_service.services.audit_dify_client import AuditModelResult
from backend.zenan_service.services.audit_service import AuditService


class FakeClient:
    def __init__(self, result: AuditModelResult | None = None):
        self.result = result or ok_result()
        self.calls = 0
        self.last_inputs: dict[str, str] = {}
        self.last_timeout = 0.0

    def evaluate(self, inputs: dict[str, str], timeout: float) -> AuditModelResult:
        self.calls += 1
        self.last_inputs = dict(inputs)
        self.last_timeout = timeout
        return self.result


def ok_result(**overrides) -> AuditModelResult:
    data = dict(
        audit_status="approved",
        decision="approved",
        risk_level="low",
        reason="校验通过",
        violations=[],
        missing_info=[],
        suggested_fix=None,
        confidence=0.95,
        audit_model="deepseek-v4-flash",
        latency_ms=5,
        audit_log_id=101,
    )
    data.update(overrides)
    return AuditModelResult(**data)


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=False,
        audit_model_name="deepseek-v4-flash",
        dify_base_url="http://dify.local/v1",
        dify_api_key="app-test",
        database_url=f"sqlite:///{(tmp_path / 'write_ops_test.db').as_posix()}",
        data_dir=tmp_path / "data",
        db_fallback_to_sqlite=True,
    )
    # 旧用例在隔离 SQLite 中验证业务规则；鉴权开关由 test_auth.py 单独覆盖。
    base.setdefault("auth_required", False)
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def env(tmp_path):
    created = []

    def _make(result: AuditModelResult | None = None, mock: bool = False, **overrides):
        if mock:
            overrides.setdefault("mock_base_services", True)
        settings = make_settings(tmp_path, **overrides)
        fake = None
        audit_service = None
        if not mock:
            fake = FakeClient(result)
            audit_service = AuditService(settings, fake, audit_model=settings.audit_model_name)
        app = create_app(settings, audit_service=audit_service)
        entry = {
            "app": app,
            "client": TestClient(app),
            "fake": fake,
            "settings": settings,
        }
        created.append(entry)
        return entry

    yield _make
    for entry in created:
        entry["app"].state.db.close()


def seed_lead(app, **overrides) -> int:
    data = dict(
        customer_name="张三",
        contact_info="13800000000",
        status="new",
        owner_employee_id=7,
        lost_reason=None,
    )
    data.update(overrides)
    session = app.state.db.session()
    try:
        lead = CrmLead(**data)
        session.add(lead)
        session.commit()
        return int(lead.id)
    finally:
        session.close()


def get_lead(app, lead_id: int):
    session = app.state.db.session()
    try:
        return session.get(CrmLead, lead_id)
    finally:
        session.close()


def get_log(app, request_id: str):
    session = app.state.db.session()
    try:
        return session.query(WriteOperationLog).filter_by(request_id=request_id).first()
    finally:
        session.close()


def preview_body(lead_id, target_status: str = "contacting", *, params: dict | None = None, **overrides):
    body = {
        "action_id": "crm.lead.update_status",
        "params": {"lead_id": lead_id, "target_status": target_status},
        "conversation_id": "conv-1",
        "turn_id": "turn-1",
        "operator_id": 7,
        "operator_role": "employee",
        "reason": "",
        "user_message": "把这个客户标记为跟进中",
        "primary_model": "qwen-plus",
    }
    if params:
        body["params"].update(params)
    body.update(overrides)
    return body


def confirm_body(request_id: str, token: str, **overrides):
    body = {
        "request_id": request_id,
        "confirm_token": token,
        "confirm_turn_id": "turn-2",
        "conversation_id": "conv-1",
        "operator_id": 7,
        "operator_role": "employee",
        "user_confirmation": "确认",
    }
    body.update(overrides)
    return body


def preview(client, lead_id, target_status="contacting", *, params=None, **overrides):
    return client.post(
        "/api/zenan/write-ops/preview",
        json=preview_body(lead_id, target_status, params=params, **overrides),
    )


def confirm(client, data: dict, **overrides):
    return client.post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(data["request_id"], data["confirm_token"], **overrides),
    )


# ---------- 基本流程与安全校验 ----------
def test_catalog_and_preview_does_not_write(env):
    e = env()
    lead_id = seed_lead(e["app"])

    r = e["client"].get("/api/zenan/write-ops/catalog")
    assert r.status_code == 200
    actions = r.json()["data"]["actions"]
    ids = [a["action_id"] for a in actions]
    assert "crm.lead.update_status" in ids
    assert all(a["requires_manual_confirm"] for a in actions)

    r = preview(e["client"], lead_id)
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["status"] == "pending_confirm"
    assert data["risk_level"] == "medium"
    assert data["action_type"] == "db_write"
    assert data["confirm_token"]
    assert data["confirm_ttl_seconds"] == 600
    assert data["changes"] == [
        {"field": "status", "label": "状态", "before": "new", "after": "contacting"}
    ]
    assert data["summary"].startswith("将客户「张三」")
    assert get_lead(e["app"], lead_id).status == "new"

    r2 = e["client"].get(f"/api/zenan/write-ops/{data['request_id']}")
    assert r2.status_code == 200
    d2 = r2.json()["data"]
    assert "confirm_token" not in d2
    assert [ev["event_type"] for ev in d2["events"]] == ["proposed"]
    assert e["fake"].calls == 0


def test_confirm_executes_once_with_audit(env):
    e = env()
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id).json()["data"]

    r = confirm(e["client"], p)
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["status"] == "executed"
    assert data["audit_status"] == "approved"
    assert data["audit_model"] == "deepseek-v4-flash"
    assert data["result"]["status"] == "contacting"
    assert data["confirmed_by"] == 7
    assert [ev["event_type"] for ev in data["events"]] == ["proposed", "executed"]
    assert get_lead(e["app"], lead_id).status == "contacting"
    assert e["fake"].calls == 1

    inputs = e["fake"].last_inputs
    assert inputs["action_type"] == "db_write"
    assert inputs["primary_model"] == "qwen-plus"
    payload = json.loads(inputs["payload_json"])
    assert payload["request_id"] == p["request_id"]
    assert payload["before"]["status"] == "new"
    assert payload["after"]["status"] == "contacting"
    assert payload["changes"][0]["field"] == "status"

    # 重复确认：幂等返回，不重复审计、不重复写库
    r2 = confirm(e["client"], p)
    assert r2.status_code == 200
    assert r2.json()["code"] == 0
    assert r2.json()["data"]["duplicate"] is True
    assert e["fake"].calls == 1
    assert get_lead(e["app"], lead_id).status == "contacting"
    log = get_log(e["app"], p["request_id"])
    assert log.confirm_token_hash is None
    assert log.audit_status == "approved"
    assert log.audit_reason == "校验通过"


def test_permission_blocks_other_employee_and_readonly_roles(env):
    e = env()
    lead_id = seed_lead(e["app"], owner_employee_id=7)

    r = preview(e["client"], lead_id, operator_id=8)
    assert r.status_code == 403
    assert r.json()["code"] == 4030

    r = preview(e["client"], lead_id, operator_role="team_leader")
    assert r.status_code == 403
    assert r.json()["code"] == 4030

    r = preview(e["client"], lead_id, operator_role="student")
    assert r.status_code == 403

    r = preview(e["client"], lead_id, operator_id=99, operator_role="manager")
    assert r.status_code == 200
    assert r.json()["code"] == 0
    assert e["fake"].calls == 0


def test_state_machine_and_required_fields(env):
    e = env()
    lead_id = seed_lead(e["app"], status="new", owner_employee_id=7)

    r = preview(e["client"], lead_id, "qualified")
    assert r.status_code == 400
    assert r.json()["code"] == 4001
    assert "非法状态流转" in r.json()["message"]

    # lost 必须 lost_reason
    r = preview(e["client"], lead_id, "lost", reason="客户不考虑")
    assert r.status_code == 400
    assert r.json()["code"] == 4001
    assert "lost_reason" in r.json()["message"]

    # 高风险（signed/lost）必须 reason
    r = preview(
        e["client"], lead_id, "lost",
        params={"lost_reason": "预算不足"},
    )
    assert r.status_code == 400
    assert r.json()["code"] == 4001
    assert "reason" in r.json()["message"]

    r = preview(
        e["client"], lead_id, "lost",
        reason="客户明确放弃", params={"lost_reason": "预算不足"},
    )
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["risk_level"] == "high"
    assert d["action_type"] == "high_risk"
    assert d["requires_reason"] is True
    assert d["warnings"]
    assert d["after"] == {"status": "lost", "lost_reason": "预算不足"}
    assert d["changes"] == [
        {"field": "status", "label": "状态", "before": "new", "after": "lost"},
        {"field": "lost_reason", "label": "流失原因", "before": None, "after": "预算不足"},
    ]


def test_token_checks_operator_and_expiry(env):
    e = env()
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id).json()["data"]

    r = confirm(e["client"], {**p, "confirm_token": "wrong-token"})
    assert r.status_code == 403
    assert r.json()["code"] == 4030

    r = confirm(e["client"], p, operator_id=8)
    assert r.status_code == 403
    assert r.json()["code"] == 4030

    r = confirm(e["client"], p, conversation_id="conv-2")
    assert r.status_code == 400
    assert r.json()["code"] == 4001

    session = e["app"].state.db.session()
    try:
        log = session.query(WriteOperationLog).filter_by(request_id=p["request_id"]).first()
        log.confirm_expire_at = datetime.now() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()

    r = confirm(e["client"], p)
    assert r.status_code == 409
    assert r.json()["code"] == 4090
    assert "过期" in r.json()["message"]
    assert get_lead(e["app"], lead_id).status == "new"
    assert e["fake"].calls == 0


def test_cancel_blocks_confirm_and_is_idempotent(env):
    e = env()
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id).json()["data"]
    cancel_body = {
        "request_id": p["request_id"],
        "conversation_id": "conv-1",
        "turn_id": "turn-2",
        "operator_id": 7,
        "operator_role": "employee",
        "reason": "用户改主意",
    }

    r = e["client"].post("/api/zenan/write-ops/cancel", json=cancel_body)
    assert r.status_code == 200
    assert r.json()["code"] == 0
    assert r.json()["data"]["status"] == "cancelled"

    r2 = e["client"].post("/api/zenan/write-ops/cancel", json=cancel_body)
    assert r2.status_code == 200
    assert r2.json()["data"]["already_cancelled"] is True

    r3 = confirm(e["client"], p)
    assert r3.status_code == 409
    assert r3.json()["code"] == 4090
    assert get_lead(e["app"], lead_id).status == "new"
    assert e["fake"].calls == 0

    p2 = preview(e["client"], lead_id).json()["data"]
    r4 = e["client"].post(
        "/api/zenan/write-ops/cancel",
        json={**cancel_body, "request_id": p2["request_id"], "operator_id": 8},
    )
    assert r4.status_code == 403
    assert r4.json()["code"] == 4030


# ---------- 状态漂移与审计门禁 ----------
def test_stale_plan_detected_on_concurrent_status_change(env):
    e = env()
    lead_id = seed_lead(e["app"], status="new")
    p = preview(e["client"], lead_id).json()["data"]

    session = e["app"].state.db.session()
    try:
        lead = session.get(CrmLead, lead_id)
        lead.status = "contacting"
        session.commit()
    finally:
        session.close()

    r = confirm(e["client"], p)
    assert r.status_code == 409
    assert r.json()["code"] == 4090
    assert "过期" in r.json()["message"] or "变化" in r.json()["message"]
    assert get_lead(e["app"], lead_id).status == "contacting"
    log = get_log(e["app"], p["request_id"])
    assert log.status == "failed"
    assert e["fake"].calls == 0


def test_stale_plan_detected_by_hash_on_other_field_change(env):
    e = env()
    lead_id = seed_lead(e["app"], status="new")
    p = preview(e["client"], lead_id).json()["data"]

    session = e["app"].state.db.session()
    try:
        lead = session.get(CrmLead, lead_id)
        lead.lost_reason = "并发修改"
        session.commit()
    finally:
        session.close()

    r = confirm(e["client"], p)
    assert r.status_code == 409
    assert r.json()["code"] == 4090
    assert get_lead(e["app"], lead_id).status == "new"
    assert get_log(e["app"], p["request_id"]).status == "failed"
    assert e["fake"].calls == 0


def test_audit_rejected_forbids_write(env):
    e = env(result=ok_result(
        audit_status="rejected", decision="rejected", risk_level="high",
        reason="越权写库", confidence=0.95,
    ))
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id).json()["data"]

    r = confirm(e["client"], p)
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 4003
    assert body["data"]["status"] == "rejected"
    assert body["data"]["audit_status"] == "rejected"
    assert body["data"]["audit_reason"] == "越权写库"
    assert get_lead(e["app"], lead_id).status == "new"
    assert e["fake"].calls == 1

    r2 = confirm(e["client"], p)
    assert r2.status_code == 200
    assert r2.json()["code"] == 4003
    assert get_lead(e["app"], lead_id).status == "new"
    assert e["fake"].calls == 1


def test_audit_pending_blocks_write_and_retry_allowed(env):
    e = env(result=ok_result(
        audit_status="pending", decision="needs_human", confidence=0.6, reason="缺少依据",
    ))
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id).json()["data"]

    r = confirm(e["client"], p)
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert body["data"]["status"] == "pending_audit"
    assert body["data"]["audit_status"] == "pending"
    assert body["data"]["audit_violations"] == ["NEEDS_HUMAN"]
    assert get_lead(e["app"], lead_id).status == "new"
    assert e["fake"].calls == 1

    # 审计 pending 时保留可重试能力：补齐后同一令牌再次确认即可执行
    e["fake"].result = ok_result()
    r2 = confirm(e["client"], p)
    assert r2.status_code == 200
    assert r2.json()["code"] == 0
    assert r2.json()["data"]["status"] == "executed"
    assert get_lead(e["app"], lead_id).status == "contacting"
    assert e["fake"].calls == 2


def test_audit_unavailable_does_not_write(env):
    e = env(result=AuditModelResult(error="timeout", error_message="timeout", audit_model="deepseek-v4-flash"))
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id).json()["data"]

    r = confirm(e["client"], p)
    assert r.status_code == 503
    body = r.json()
    assert body["code"] == 5000
    assert body["data"]["status"] == "pending_audit"
    assert body["data"]["audit_status"] == "pending"
    assert body["data"]["audit_violations"] == ["AUDIT_LLM_UNAVAILABLE"]
    assert get_lead(e["app"], lead_id).status == "new"


def test_same_model_audit_rejects_without_llm_call(env):
    e = env()
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id, primary_model="DeepSeek-V4-Flash").json()["data"]

    r = confirm(e["client"], p)
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 4003
    assert "AUDIT_MODEL_SAME_AS_PRIMARY" in body["data"]["audit_violations"]
    assert get_lead(e["app"], lead_id).status == "new"
    assert e["fake"].calls == 0


# ---------- 补偿 / 回滚 ----------
def test_compensate_flow_restores_state(env):
    e = env()
    lead_id = seed_lead(e["app"], status="new")
    p = preview(e["client"], lead_id).json()["data"]
    assert confirm(e["client"], p).json()["code"] == 0
    assert get_lead(e["app"], lead_id).status == "contacting"

    comp_body = {
        "conversation_id": "conv-1",
        "turn_id": "turn-3",
        "request_id": p["request_id"],
        "operator_id": 99,
        "operator_role": "manager",
        "reason": "用户更正",
        "user_message": "帮我撤销刚才的状态修改",
        "primary_model": "qwen-plus",
    }
    r = e["client"].post("/api/zenan/write-ops/compensate/preview", json=comp_body)
    assert r.status_code == 200
    c = r.json()["data"]
    assert c["operation_kind"] == "compensate"
    assert c["compensate_of_request_id"] == p["request_id"]
    assert c["status"] == "pending_confirm"
    assert c["risk_level"] == "high"
    assert c["requires_reason"] is True
    assert get_lead(e["app"], lead_id).status == "contacting"  # 预览不写库

    r_emp = e["client"].post(
        "/api/zenan/write-ops/compensate/preview",
        json={**comp_body, "operator_role": "employee", "operator_id": 7},
    )
    assert r_emp.status_code == 403
    assert r_emp.json()["code"] == 4030

    r2 = confirm(e["client"], c, operator_id=99, operator_role="manager")
    assert r2.status_code == 200
    body = r2.json()
    assert body["code"] == 0
    assert body["data"]["status"] == "executed"
    assert get_lead(e["app"], lead_id).status == "new"
    original = get_log(e["app"], p["request_id"])
    assert original.status == "compensated"
    assert original.compensated_by_request_id == c["request_id"]
    r_orig = e["client"].get(f"/api/zenan/write-ops/{p['request_id']}")
    assert "compensated" in [ev["event_type"] for ev in r_orig.json()["data"]["events"]]

    # 不能重复补偿
    r3 = e["client"].post("/api/zenan/write-ops/compensate/preview", json=comp_body)
    assert r3.status_code == 409
    assert r3.json()["code"] == 4090


def test_compensate_requires_executed_and_within_window(env):
    e = env()
    lead_id = seed_lead(e["app"], status="new")
    comp_body = {
        "conversation_id": "conv-1",
        "turn_id": "turn-3",
        "operator_id": 99,
        "operator_role": "manager",
        "reason": "用户更正",
        "primary_model": "qwen-plus",
    }

    # 未执行的申请不能补偿
    p1 = preview(e["client"], lead_id).json()["data"]
    r = e["client"].post(
        "/api/zenan/write-ops/compensate/preview",
        json={**comp_body, "request_id": p1["request_id"]},
    )
    assert r.status_code == 409
    assert r.json()["code"] == 4090

    # 已执行但超过时间窗口
    p2 = preview(e["client"], lead_id).json()["data"]
    assert confirm(e["client"], p2).json()["code"] == 0
    session = e["app"].state.db.session()
    try:
        log = session.query(WriteOperationLog).filter_by(request_id=p2["request_id"]).first()
        log.confirmed_at = datetime.now() - timedelta(days=3)
        session.commit()
    finally:
        session.close()
    r = e["client"].post(
        "/api/zenan/write-ops/compensate/preview",
        json={**comp_body, "request_id": p2["request_id"]},
    )
    assert r.status_code == 409
    assert r.json()["code"] == 4090
    assert "时间窗口" in r.json()["message"]


# ---------- 请求校验与 Mock 端到端 ----------
def test_validation_and_not_found_errors(env):
    e = env()
    r = preview(e["client"], 1, action_id="no.such.action")
    assert r.status_code == 400
    assert r.json()["code"] == 4001

    r = preview(e["client"], 9999)
    assert r.status_code == 404
    assert r.json()["code"] == 4040

    lead_id = seed_lead(e["app"])
    r = preview(e["client"], lead_id, "new")
    assert r.status_code == 400
    assert r.json()["code"] == 4001
    assert "无需重复修改" in r.json()["message"]

    r = e["client"].get("/api/zenan/write-ops/nope")
    assert r.status_code == 404
    assert r.json()["code"] == 4040

    p = preview(e["client"], lead_id).json()["data"]
    r = e["client"].post("/api/zenan/write-ops/confirm", json={"request_id": p["request_id"]})
    assert r.status_code == 400
    assert r.json()["code"] == 4001


def test_mock_mode_end_to_end(env):
    e = env(mock=True)
    lead_id = seed_lead(e["app"])
    p = preview(e["client"], lead_id).json()["data"]

    r = confirm(e["client"], p)
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    assert body["data"]["status"] == "executed"
    assert body["data"]["audit_model"] == "mock-audit"
    assert get_lead(e["app"], lead_id).status == "contacting"
