"""M3-01/M3-02/M3-03 意向客户录入、查询、状态与历史测试。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import CrmFollowUp, CrmLead, SysUser
from backend.zenan_service.services.audit_dify_client import AuditModelResult
from backend.zenan_service.services.audit_service import AuditService
from backend.zenan_service.services.lead_service import LeadService


class FakeAuditClient:
    def __init__(self, result: AuditModelResult | None = None):
        self.result = result or ok_result()
        self.calls = 0
        self.last_inputs: dict[str, str] | None = None

    def evaluate(self, inputs: dict[str, str], timeout: float) -> AuditModelResult:
        self.calls += 1
        self.last_inputs = dict(inputs)
        return self.result


def ok_result(**overrides) -> AuditModelResult:
    data = dict(
        audit_status="approved",
        decision="approved",
        risk_level="high",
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


class FakeExtractionService:
    """模拟 M1-02 抽取结果（避免测试依赖 Dify）。"""

    def __init__(self, fields: dict | None = None):
        self.fields = fields if fields is not None else {
            "name": {"value": "张三", "confidence": 0.9},
            "phone": {"value": "13800000000", "confidence": 0.95},
            "gender": {"value": "男", "confidence": 0.9},
            "age": {"value": 22, "confidence": 0.9},
            "education": {"value": "bachelor", "confidence": 0.8},
            "intended_country": {"value": "新加坡", "confidence": 0.85},
            "intended_major": {"value": "计算机", "confidence": 0.8},
            "school": {"value": "某大学", "confidence": 0.8},
        }
        self.calls = 0

    def extract(self, text, segments=None, record=None, *, operator_id=None):
        self.calls += 1
        return {
            "fields": self.fields,
            "missing_fields": [],
            "ambiguous_fields": [],
            "warnings": [],
            "needs_review": False,
            "meta": {"mode": "fake"},
        }


class FakeAsrClient:
    def __init__(self, transcript: str = "我叫张三，电话13800000000，想去新加坡读计算机"):
        self.transcript = transcript
        self.calls = 0

    def transcribe(self, content: bytes, filename: str, operator_id: str | None = None):
        self.calls += 1
        return SimpleNamespace(
            transcript=self.transcript,
            model="dify-audio-to-text",
            latency_ms=12,
        )


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=False,
        audit_model_name="deepseek-v4-flash",
        dify_base_url="http://dify.local/v1",
        dify_api_key="app-test",
        database_url=f"sqlite:///{(tmp_path / 'leads_test.db').as_posix()}",
        data_dir=tmp_path / "data",
        db_fallback_to_sqlite=True,
    )
    # 旧用例在隔离 SQLite 中验证业务规则；鉴权开关由 test_auth.py 单独覆盖。
    base.setdefault("auth_required", False)
    base.update(overrides)
    return Settings(**base)


def seed_user(app, *, user_id: int, real_name: str, user_type: str, department: str = "留学一部"):
    session = app.state.db.session()
    try:
        user = SysUser(
            id=user_id,
            username=f"user{user_id}",
            real_name=real_name,
            user_type=user_type,
            department=department,
            status="normal",
        )
        session.add(user)
        session.commit()
    finally:
        session.close()


def seed_lead(app, **overrides) -> int:
    data = dict(
        customer_name="张三",
        contact_info="13800000000",
        status="new",
        owner_employee_id=7,
        intended_country="新加坡",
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


@pytest.fixture
def env(tmp_path):
    created = []

    def _make(fields: dict | None = None):
        settings = make_settings(tmp_path)
        fake = FakeAuditClient()
        audit_service = AuditService(settings, fake, audit_model=settings.audit_model_name)
        app = create_app(settings, audit_service=audit_service)
        app.state.lead_service = LeadService(
            settings,
            app.state.db,
            extraction_service=FakeExtractionService(fields),
        )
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


def preview_body(**overrides) -> dict:
    body = {
        "action_id": "crm.lead.create",
        "params": {
            "customer_name": "李四",
            "contact_info": "13900000000",
            "intended_country": "德国",
            "owner_employee_id": 7,
            "gender": "M",
            "source_channel": "referral",
        },
        "conversation_id": "conv-lead",
        "turn_id": "turn-1",
        "operator_id": 7,
        "operator_role": "employee",
        "reason": "顾客主动咨询，录入意向客户",
        "user_message": "帮我录入一个新客户李四",
        "primary_model": "qwen-plus",
    }
    body.update(overrides)
    return body


def confirm_body(request_id: str, token: str, **overrides) -> dict:
    body = {
        "request_id": request_id,
        "confirm_token": token,
        "confirm_turn_id": "turn-2",
        "conversation_id": "conv-lead",
        "operator_id": 7,
        "operator_role": "employee",
        "user_confirmation": "确认录入",
    }
    body.update(overrides)
    return body


# ---------- M3-01 录入 ----------
def test_intake_preview_does_not_write_and_maps_fields(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee")
    r = e["client"].post(
        "/api/zenan/leads/intake/preview",
        json={
            "text": "我叫张三，电话13800000000，男，22岁，本科，想去新加坡读计算机",
            "operator_id": 7,
            "operator_role": "employee",
        },
    )
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["preview"]["customer_name"] == "张三"
    # 全局脱敏：手机号在响应中掩码
    assert data["preview"]["contact_info"] != "13800000000"
    assert "*" in data["preview"]["contact_info"]
    assert data["preview"]["intended_country"] == "新加坡"
    assert data["preview"]["owner"] == {"owner_employee_id": 7, "owner_name": "王顾问"}
    assert data["validation_errors"] == []
    assert data["write_op"]["action_id"] == "crm.lead.create"
    assert data["write_op"]["params"]["owner_employee_id"] == 7
    assert data["write_op"]["params"]["customer_name"] == "张三"
    assert data["needs_confirmation"] is True
    # 预览不写库
    session = e["app"].state.db.session()
    try:
        assert session.query(CrmLead).count() == 0
    finally:
        session.close()


def test_intake_preview_blocks_duplicate_and_missing_owner(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee")
    seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    r = e["client"].post(
        "/api/zenan/leads/intake/preview",
        json={
            "text": "张三 13800000000",
            "operator_id": 7,
            "operator_role": "employee",
        },
    )
    data = r.json()["data"]
    assert data["duplicates"]["is_duplicate"] is True
    assert data["duplicate_warnings"]
    assert data["write_op"]["params"]["allow_duplicate"] is False

    # admin 必须显式指定跟进人
    r2 = e["client"].post(
        "/api/zenan/leads/intake/preview",
        json={
            "fields": {"customer_name": "王五", "contact_info": "13900000000"},
            "operator_id": 1,
            "operator_role": "admin",
        },
    )
    data2 = r2.json()["data"]
    assert any("owner_employee_id" in item for item in data2["validation_errors"])


def test_create_lead_through_write_ops(env):
    e = env()
    seed_user(e["app"], user_id=1, real_name="管理员", user_type="admin")
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee")
    client = e["client"]

    r = client.post("/api/zenan/write-ops/preview", json=preview_body())
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["status"] == "pending_confirm"
    session = e["app"].state.db.session()
    try:
        assert session.query(CrmLead).count() == 0
    finally:
        session.close()

    r2 = client.post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(data["request_id"], data["confirm_token"]),
    )
    assert r2.status_code == 200
    result = r2.json()["data"]["result"]
    assert result["created"] is True
    assert result["status"] == "new"
    assert result["receipt_no"].startswith("CJ-")
    r3 = client.get(
        f"/api/zenan/leads/{result['lead_id']}/history",
        params={"operator_id": 7, "operator_role": "employee"},
    )
    history = r3.json()["data"]
    assert history["total"] == 1
    assert history["items"][0]["action"] == "create"
    assert history["items"][0]["from_status"] is None
    assert history["items"][0]["to_status"] == "new"
    session = e["app"].state.db.session()
    try:
        lead = session.query(CrmLead).first()
        assert lead is not None
        assert lead.customer_name == "李四"
        assert lead.contact_info == "13900000000"
        assert lead.owner_employee_id == 7
    finally:
        session.close()


def test_create_lead_duplicate_blocked_unless_allowed(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee")
    seed_lead(e["app"], customer_name="李四", contact_info="13900000000")
    r = e["client"].post("/api/zenan/write-ops/preview", json=preview_body())
    assert r.status_code == 400
    assert r.json()["code"] == 4001
    assert "重复" in r.json()["message"]

    body = preview_body()
    body["params"]["allow_duplicate"] = True
    r2 = e["client"].post("/api/zenan/write-ops/preview", json=body)
    assert r2.status_code == 200
    assert r2.json()["data"]["status"] == "pending_confirm"


# ---------- M3-02 查询 ----------
def test_list_leads_role_scope(env):
    e = env()
    seed_user(e["app"], user_id=1, real_name="管理员", user_type="admin")
    seed_user(e["app"], user_id=2, real_name="经理", user_type="manager", department="留学一部")
    seed_user(e["app"], user_id=3, real_name="组长", user_type="teacher", department="留学一部")
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee", department="留学一部")
    seed_user(e["app"], user_id=8, real_name="赵顾问", user_type="employee", department="留学二部")
    seed_lead(e["app"], owner_employee_id=7, customer_name="张三")
    seed_lead(e["app"], owner_employee_id=8, customer_name="赵六")
    client = e["client"]

    r_admin = client.get("/api/zenan/leads", params={"operator_id": 1, "operator_role": "admin"})
    assert r_admin.json()["data"]["total"] == 2

    r_emp = client.get("/api/zenan/leads", params={"operator_id": 7, "operator_role": "employee"})
    assert r_emp.json()["data"]["total"] == 1
    assert r_emp.json()["data"]["items"][0]["customer_name"] == "张三"

    r_leader = client.get(
        "/api/zenan/leads", params={"operator_id": 3, "operator_role": "team_leader"}
    )
    assert r_leader.json()["data"]["total"] == 1

    r_cross = client.get(
        "/api/zenan/leads",
        params={"operator_id": 7, "operator_role": "employee", "owner_employee_id": 8},
    )
    assert r_cross.status_code == 403
    assert r_cross.json()["code"] == 4030


def test_search_leads_natural_language(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee", department="留学一部")
    seed_lead(e["app"], owner_employee_id=7, customer_name="张三", status="contacting")
    seed_lead(e["app"], owner_employee_id=7, customer_name="李四", status="new", intended_country="德国")
    client = e["client"]

    r = client.get(
        "/api/zenan/leads/search",
        params={"query": "我的跟进中客户", "operator_id": 7, "operator_role": "employee"},
    )
    data = r.json()["data"]
    assert data["parsed"]["filters"]["status"] == "contacting"
    assert data["parsed"]["filters"]["mine"] is True
    assert data["result"]["total"] == 1
    assert data["result"]["items"][0]["customer_name"] == "张三"

    r2 = client.post(
        "/api/zenan/leads/search",
        json={"query": "德国的客户", "operator_id": 7, "operator_role": "employee"},
    )
    data2 = r2.json()["data"]
    assert data2["parsed"]["filters"]["country"] == "德国"
    assert data2["result"]["total"] == 1
    assert data2["result"]["items"][0]["customer_name"] == "李四"

    r3 = client.get(
        "/api/zenan/leads/search",
        params={"query": "张三的客户", "operator_id": 7, "operator_role": "employee"},
    )
    data3 = r3.json()["data"]
    assert data3["parsed"]["filters"]["name"] == "张三"
    assert data3["result"]["total"] == 1


def test_get_lead_detail_with_followups_and_history(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee")
    lead_id = seed_lead(e["app"], owner_employee_id=7)
    session = e["app"].state.db.session()
    try:
        session.add(
            CrmFollowUp(
                lead_id=lead_id,
                employee_id=7,
                follow_type="call",
                content="首次电话沟通，有意向",
            )
        )
        session.commit()
    finally:
        session.close()

    r = e["client"].get(
        f"/api/zenan/leads/{lead_id}",
        params={"operator_id": 7, "operator_role": "employee"},
    )
    data = r.json()["data"]
    assert data["id"] == lead_id
    assert len(data["follow_ups"]) == 1
    assert data["follow_ups"][0]["content"] == "首次电话沟通，有意向"
    assert data["owner"]["id"] == 7
    assert data["status_history"] == []


# ---------- M3-03 状态更新与历史 ----------
def test_update_status_and_history_via_write_ops(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee")
    lead_id = seed_lead(e["app"], owner_employee_id=7, status="contacting")

    update_body = {
        "action_id": "crm.lead.update_status",
        "params": {"lead_id": lead_id, "target_status": "qualified"},
        "conversation_id": "conv-status",
        "turn_id": "turn-1",
        "operator_id": 7,
        "operator_role": "employee",
        "reason": "已确认预算与意向国家",
        "user_message": "把张三标记为有意向",
        "primary_model": "qwen-plus",
    }
    r = e["client"].post("/api/zenan/write-ops/preview", json=update_body)
    assert r.status_code == 200
    data = r.json()["data"]
    session = e["app"].state.db.session()
    try:
        assert session.query(CrmLead).filter(CrmLead.id == lead_id).first()
    finally:
        session.close()
    r2 = e["client"].post(
        "/api/zenan/write-ops/confirm",
        json={
            "request_id": data["request_id"],
            "confirm_token": data["confirm_token"],
            "confirm_turn_id": "turn-2",
            "conversation_id": "conv-status",
            "operator_id": 7,
            "operator_role": "employee",
            "user_confirmation": "确认更新状态",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["data"]["result"]["status"] == "qualified"
    import json as _json
    audit_payload = _json.loads(e["fake"].last_inputs["payload_json"])
    assert audit_payload["permission_check"]
    assert "employee" in audit_payload["permission_check"]

    r3 = e["client"].get(
        f"/api/zenan/leads/{lead_id}/history",
        params={"operator_id": 7, "operator_role": "employee"},
    )
    history = r3.json()["data"]
    assert history["total"] == 1
    item = history["items"][0]
    assert item["action"] == "update_status"
    assert item["from_status"] == "contacting"
    assert item["to_status"] == "qualified"
    assert item["operator_name"] == "王顾问"
    assert item["reason"] == "已确认预算与意向国家"

    r4 = e["client"].get(
        f"/api/zenan/leads/{lead_id}",
        params={"operator_id": 7, "operator_role": "employee"},
    )
    detail = r4.json()["data"]
    assert detail["status"] == "qualified"
    assert len(detail["status_history"]) == 1


# ---------- 语音录入预览 ----------
def test_intake_voice_preview_uses_asr_without_persisting(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="王顾问", user_type="employee")
    fake_asr = FakeAsrClient()
    e["app"].state.lead_service.asr_client = fake_asr
    r = e["client"].post(
        "/api/zenan/leads/intake/voice/preview",
        files={"file": ("voice.mp3", b"fake-audio-bytes", "audio/mpeg")},
        data={"operator_id": "7", "operator_role": "employee"},
    )
    assert r.status_code == 200
    data = r.json()["data"]
    assert fake_asr.calls == 1
    assert data["voice"]["transcript"].startswith("我叫张三")
    assert data["preview"]["customer_name"] == "张三"
    assert data["write_op"]["action_id"] == "crm.lead.create"
    session = e["app"].state.db.session()
    try:
        assert session.query(CrmLead).count() == 0
    finally:
        session.close()
