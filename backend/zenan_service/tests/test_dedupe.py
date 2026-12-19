"""M1-07 客户查重与归并测试：查重口径 / 归并预案 / 权限 / 审计 / 留痕。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import (
    CrmFollowUp,
    CrmLead,
    CustomerMergeLog,
    WriteOperationLog,
)
from backend.zenan_service.services.audit_dify_client import AuditModelResult
from backend.zenan_service.services.audit_service import AuditService


class FakeClient:
    def __init__(self, result: AuditModelResult | None = None):
        self.result = result or ok_result()
        self.calls = 0

    def evaluate(self, inputs: dict[str, str], timeout: float) -> AuditModelResult:
        self.calls += 1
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


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=False,
        audit_model_name="deepseek-v4-flash",
        dify_base_url="http://dify.local/v1",
        dify_api_key="app-test",
        database_url=f"sqlite:///{(tmp_path / 'dedupe_test.db').as_posix()}",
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

    def _make(result: AuditModelResult | None = None, **overrides):
        settings = make_settings(tmp_path, **overrides)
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


def seed_follow_up(app, lead_id: int, content: str = "首次沟通") -> int:
    session = app.state.db.session()
    try:
        row = CrmFollowUp(lead_id=lead_id, employee_id=7, follow_type="call", content=content)
        session.add(row)
        session.commit()
        return int(row.id)
    finally:
        session.close()


def get_lead(app, lead_id: int) -> CrmLead:
    session = app.state.db.session()
    try:
        return session.get(CrmLead, lead_id)
    finally:
        session.close()


def get_follow_ups(app, lead_id: int) -> list[CrmFollowUp]:
    session = app.state.db.session()
    try:
        return list(session.query(CrmFollowUp).filter_by(lead_id=lead_id).all())
    finally:
        session.close()


def get_merge_logs(app, source_id: int | None = None) -> list[CustomerMergeLog]:
    session = app.state.db.session()
    try:
        stmt = session.query(CustomerMergeLog)
        if source_id is not None:
            stmt = stmt.filter_by(source_id=source_id)
        return list(stmt.all())
    finally:
        session.close()


def preview_body(source_id: int, target_id: int, **overrides) -> dict:
    body = {
        "action_id": "crm.lead.merge",
        "params": {"source_lead_id": source_id, "target_lead_id": target_id},
        "conversation_id": "conv-dedupe",
        "turn_id": "turn-1",
        "operator_id": 7,
        "operator_role": "employee",
        "reason": "客户确认是同一人，保留更早建档的线索",
        "user_message": "把重复的客户合并掉",
        "primary_model": "qwen-plus",
    }
    body.update(overrides)
    return body


def confirm_body(request_id: str, token: str, **overrides) -> dict:
    body = {
        "request_id": request_id,
        "confirm_token": token,
        "confirm_turn_id": "turn-2",
        "conversation_id": "conv-dedupe",
        "operator_id": 7,
        "operator_role": "employee",
        "user_confirmation": "确认合并",
    }
    body.update(overrides)
    return body


def preview(client, source_id, target_id, **overrides):
    return client.post(
        "/api/zenan/write-ops/preview", json=preview_body(source_id, target_id, **overrides)
    )


def confirm(client, data: dict, **overrides):
    return client.post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(data["request_id"], data["confirm_token"], **overrides),
    )


# ---------- 查重工具 ----------
def test_dedupe_check_exact_and_suspected(env):
    e = env()
    seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    seed_lead(e["app"], customer_name="李四", contact_info="13800000000")
    client = e["client"]

    r = client.post(
        "/api/zenan/dedupe/check",
        json={"customer_name": " 张 三 ", "contact_info": "+86 138-0000-0000"},
    )
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["is_duplicate"] is True
    assert data["match_level"] == "exact"
    assert data["suggested_action"] == "confirm_merge"
    assert data["matched_by"] == ["name", "phone"]
    assert len(data["candidates"]) == 2

    r = client.post("/api/zenan/dedupe/check", json={"customer_name": "王五", "contact_info": "13800000000"})
    data = r.json()["data"]
    assert data["is_duplicate"] is False
    assert data["match_level"] == "suspected"
    assert data["suggested_action"] == "review_then_merge_or_create"

    r = client.post("/api/zenan/dedupe/check", json={"customer_name": "不存在", "contact_info": "13999999999"})
    data = r.json()["data"]
    assert data["match_level"] == "none"
    assert data["suggested_action"] == "create_new"
    assert data["candidates"] == []


def test_dedupe_name_sql_filter_normalized(env):
    """SQL 粗筛与 normalize_name 同口径：大小写/分隔符不同也能命中。"""
    e = env()
    seed_lead(e["app"], customer_name="Zhang San", contact_info="13800000001")
    r = e["client"].post(
        "/api/zenan/dedupe/check",
        json={"customer_name": "zhang-san", "contact_info": "13800000001"},
    )
    data = r.json()["data"]
    assert data["is_duplicate"] is True
    assert data["candidates"][0]["lead_id"] == 1


def test_dedupe_for_lead_excludes_self(env):
    e = env()
    lead_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    r = e["client"].get(f"/api/zenan/dedupe/leads/{lead_id}")
    data = r.json()["data"]
    assert data["input"]["lead_id"] == lead_id
    assert data["candidates"] == []
    assert data["match_level"] == "none"


def test_dedupe_batch_and_merge_logs(env):
    e = env()
    seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    r = e["client"].post(
        "/api/zenan/dedupe/batch",
        json={"items": [
            {"customer_name": "张三", "contact_info": "13800000000"},
            {"customer_name": "王五", "contact_info": "13900000000"},
        ]},
    )
    data = r.json()["data"]
    assert data["total"] == 2
    assert data["results"][0]["result"]["match_level"] == "exact"
    assert data["results"][1]["result"]["match_level"] == "none"

    r = e["client"].get("/api/zenan/dedupe/merge-logs")
    assert r.json()["data"]["total"] == 0


# ---------- 归并写操作 ----------
def test_catalog_contains_merge_action(env):
    e = env()
    r = e["client"].get("/api/zenan/write-ops/catalog")
    ids = [a["action_id"] for a in r.json()["data"]["actions"]]
    assert "crm.lead.merge" in ids


def test_merge_preview_does_not_write(env):
    e = env()
    source_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000", intended_country="新加坡", remark=None)
    target_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000", intended_country=None, remark="已有备注")
    seed_follow_up(e["app"], source_id)

    r = preview(e["client"], source_id, target_id)
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["status"] == "pending_confirm"
    assert data["risk_level"] == "high"
    assert data["action_type"] == "high_risk"
    assert data["summary"].startswith("将来源线索")
    assert "跟进记录 1 条" in data["summary"]
    assert get_lead(e["app"], source_id).is_merged == 0
    assert get_lead(e["app"], target_id).intended_country is None
    assert get_follow_ups(e["app"], source_id)
    assert e["fake"].calls == 0

    # 确认后写库：source 标记合并、target 补空不覆盖、跟进迁移、留痕
    rc = confirm(e["client"], data)
    assert rc.status_code == 200
    body = rc.json()
    assert body["code"] == 0
    assert body["data"]["status"] == "executed"
    assert e["fake"].calls == 1

    source = get_lead(e["app"], source_id)
    target = get_lead(e["app"], target_id)
    assert source.is_merged == 1
    assert source.merged_into_id == target_id
    assert target.intended_country == "新加坡"
    assert target.remark == "已有备注"
    assert get_follow_ups(e["app"], source_id) == []
    assert len(get_follow_ups(e["app"], target_id)) == 1
    logs = get_merge_logs(e["app"], source_id)
    assert len(logs) == 1
    assert logs[0].target_id == target_id
    assert logs[0].snapshot_json["lead"]["customer_name"] == "张三"
    assert logs[0].snapshot_json["follow_up_ids"] == [1]

    rl = e["client"].get("/api/zenan/dedupe/merge-logs", params={"source_id": source_id})
    assert rl.json()["data"]["total"] == 1


def test_merge_rejects_same_lead(env):
    e = env()
    lead_id = seed_lead(e["app"])
    r = preview(e["client"], lead_id, lead_id)
    assert r.status_code == 400
    assert r.json()["code"] == 4001


def test_merge_rejects_mismatch(env):
    e = env()
    source_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    target_id = seed_lead(e["app"], customer_name="李四", contact_info="13900000000")
    r = preview(e["client"], source_id, target_id)
    assert r.status_code == 400
    assert r.json()["code"] == 4001


def test_merge_rejects_merged_source(env):
    e = env()
    source_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000", is_merged=1, merged_into_id=99)
    target_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    r = preview(e["client"], source_id, target_id)
    assert r.status_code == 400
    assert r.json()["code"] == 4001


def test_merge_requires_business_reason(env):
    e = env()
    source_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    target_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    r = preview(e["client"], source_id, target_id, reason="")
    assert r.status_code == 400
    assert r.json()["code"] == 4001


def test_merge_permission_employee_owner(env):
    e = env()
    source_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000", owner_employee_id=8)
    target_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000", owner_employee_id=7)
    r = preview(e["client"], source_id, target_id)
    assert r.status_code == 403
    assert r.json()["code"] == 4030
    # manager 允许合并任意线索
    r2 = preview(e["client"], source_id, target_id, operator_role="manager", operator_id=1)
    assert r2.status_code == 200


def test_merge_audit_rejection_blocks_write(env):
    e = env(result=ok_result(audit_status="rejected", decision="rejected", reason="理由不足", confidence=0.9))
    source_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    target_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    r = preview(e["client"], source_id, target_id)
    data = r.json()["data"]
    rc = confirm(e["client"], data)
    assert rc.status_code == 200
    assert rc.json()["code"] == 4003
    assert rc.json()["data"]["status"] == "rejected"
    assert get_lead(e["app"], source_id).is_merged == 0
    assert get_merge_logs(e["app"], source_id) == []


def test_merge_compensation_not_supported(env):
    e = env()
    source_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    target_id = seed_lead(e["app"], customer_name="张三", contact_info="13800000000")
    r = preview(e["client"], source_id, target_id)
    data = r.json()["data"]
    rc = confirm(e["client"], data)
    assert rc.json()["data"]["status"] == "executed"
    # 归并预案声明不可补偿
    assert data["reversible"] is False
    rc2 = e["client"].post(
        "/api/zenan/write-ops/compensate/preview",
        json={
            "original_request_id": data["request_id"],
            "conversation_id": "conv-dedupe",
            "turn_id": "turn-3",
            "operator_id": 7,
            "operator_role": "employee",
            "reason": "尝试回滚",
        },
    )
    assert rc2.status_code == 400
    assert rc2.json()["code"] == 4001
