"""M1-08 数据脱敏与合规测试：统一脱敏 / 角色权限 / 明文揭示留痕 / 留存期清理 / 授权登记 / 导出脱敏。"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import (
    ComplianceAccessLog,
    ComplianceAuthorization,
    ComplianceRetentionConfig,
    CrmLead,
    CustomerSource,
)
from backend.zenan_service.services.report_service import ReportService


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'compliance_test.db').as_posix()}",
        data_dir=tmp_path / "data",
        db_fallback_to_sqlite=True,
    )
    # 旧用例在隔离 SQLite 中验证业务规则；鉴权开关由 test_auth.py 单独覆盖。
    base.setdefault("auth_required", False)
    base.update(overrides)
    return Settings(**base)


def build_client(tmp_path: Path, **overrides):
    settings = make_settings(tmp_path, **overrides)
    app = create_app(settings)
    return app, TestClient(app), settings


@pytest.fixture
def env(tmp_path):
    created = []

    def _make(**overrides):
        app, client, settings = build_client(tmp_path, **overrides)
        entry = {"app": app, "client": client, "settings": settings}
        created.append(entry)
        return entry

    yield _make
    for entry in created:
        entry["app"].state.db.close()


def seed_lead(app, **overrides) -> int:
    data = dict(
        customer_name="张三",
        contact_info="13800000000 或 zhangsan@example.com",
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


def seed_source(app, **overrides) -> int:
    data = dict(
        source_type="text",
        raw_content="手机号 13800138000 邮箱 lisi@example.com",
        parse_status="success",
        parse_result={
            "fields": {
                "phone": {"value": "13800138000", "sources": ["rule"]},
                "email": {"value": "lisi@example.com", "sources": ["llm"]},
            }
        },
        operator_id=12,
    )
    data.update(overrides)
    session = app.state.db.session()
    try:
        row = CustomerSource(**data)
        session.add(row)
        session.commit()
        return int(row.id)
    finally:
        session.close()


def test_policy_matrix(env):
    e = env()
    resp = e["client"].get("/api/zenan/compliance/policy")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "reveal_contact" in data["roles"]["admin"]
    assert "execute_cleanup" in data["roles"]["admin"]
    assert "execute_cleanup" not in data["roles"]["manager"]
    assert data["roles"]["employee"] == []
    assert data["roles"]["team_leader"] == []
    assert "customer_source" in data["retention_defaults"]
    assert "write_operation_log" in data["cleanup_supported"]


def test_json_response_is_masked_and_db_keeps_plaintext(env):
    e = env()
    source_id = seed_source(e["app"])
    resp = e["client"].get(f"/api/zenan/sources/{source_id}")
    assert resp.status_code == 200
    body = resp.text
    assert "13800138000" not in body
    assert "lisi@example.com" not in body
    assert "138****8000" in body
    assert "l***@example.com" in body
    # 数据库里仍然是原文
    session = e["app"].state.db.session()
    try:
        row = session.get(CustomerSource, source_id)
        assert "13800138000" in row.raw_content
    finally:
        session.close()


def test_list_endpoint_is_masked(env):
    e = env()
    seed_source(
        e["app"],
        raw_content="电话 13912345678",
        parse_status="pending",
        parse_result={"fields": {"phone": {"value": "13912345678"}}},
    )
    resp = e["client"].get("/api/zenan/sources", params={"operator_role": "employee"})
    assert resp.status_code == 200
    assert "13912345678" not in resp.text
    assert "139****5678" in resp.text


def test_reveal_requires_role_purpose_and_authorization(env):
    e = env()
    lead_id = seed_lead(e["app"])
    client = e["client"]

    # employee 不能看明文
    resp = client.post(
        "/api/zenan/compliance/reveal",
        json={
            "target_type": "lead",
            "target_id": lead_id,
            "purpose": "联系客户",
            "operator_id": 7,
            "operator_role": "employee",
        },
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 4030

    # admin 没有授权也不能看明文
    resp = client.post(
        "/api/zenan/compliance/reveal",
        json={
            "target_type": "lead",
            "target_id": lead_id,
            "purpose": "联系客户",
            "operator_id": 1,
            "operator_role": "admin",
        },
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 4030

    # 登记授权（缺 purpose 的验证交给 reveal）
    resp = client.post(
        "/api/zenan/compliance/authorizations",
        json={
            "subject_type": "lead",
            "subject_id": lead_id,
            "auth_type": "service_scope",
            "auth_ref": "service-agreement-001",
            "scope": "contact",
            "granted_by": "客户本人",
            "operator_id": 1,
            "operator_role": "admin",
        },
    )
    assert resp.status_code == 200, resp.text
    auth_id = resp.json()["data"]["id"]
    assert resp.json()["data"]["status"] == "active"

    # 缺 purpose 不行
    resp = client.post(
        "/api/zenan/compliance/reveal",
        json={
            "target_type": "lead",
            "target_id": lead_id,
            "purpose": "",
            "operator_id": 1,
            "operator_role": "admin",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001

    # 有授权 + 目的 → 明文（该接口豁免响应脱敏）
    resp = client.post(
        "/api/zenan/compliance/reveal",
        json={
            "target_type": "lead",
            "target_id": lead_id,
            "fields": ["contact_info"],
            "purpose": "顾问电话联系客户确认背景",
            "operator_id": 1,
            "operator_role": "admin",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["fields"]["contact_info"] == "13800000000 或 zhangsan@example.com"
    assert data["authorization"]["id"] == auth_id
    assert data["access_log_id"] > 0

    # 访问日志能查到，且 employee 不能查日志
    resp = client.get(
        "/api/zenan/compliance/access-logs", params={"operator_role": "admin"}
    )
    assert resp.status_code == 200
    logs = resp.json()["data"]
    assert any(item["action"] == "reveal" and item["purpose"] == "顾问电话联系客户确认背景" for item in logs)
    resp = client.get(
        "/api/zenan/compliance/access-logs", params={"operator_role": "employee"}
    )
    assert resp.status_code == 403

    # 撤销授权后不能再揭示
    resp = client.post(
        f"/api/zenan/compliance/authorizations/{auth_id}/revoke",
        json={"operator_id": 1, "operator_role": "admin", "purpose": "客户撤回授权"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "revoked"
    resp = client.post(
        "/api/zenan/compliance/reveal",
        json={
            "target_type": "lead",
            "target_id": lead_id,
            "purpose": "再次联系",
            "operator_id": 1,
            "operator_role": "admin",
        },
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 4030


def test_expired_authorization_is_rejected(env):
    e = env()
    lead_id = seed_lead(e["app"])
    session = e["app"].state.db.session()
    try:
        session.add(
            ComplianceAuthorization(
                subject_type="lead",
                subject_id=lead_id,
                auth_type="service_scope",
                auth_ref="expired-001",
                scope="contact",
                granted_at=datetime.now() - timedelta(days=10),
                expires_at=datetime.now() - timedelta(days=1),
                status="active",
                create_time=datetime.now() - timedelta(days=10),
            )
        )
        session.commit()
    finally:
        session.close()
    resp = e["client"].post(
        "/api/zenan/compliance/reveal",
        json={
            "target_type": "lead",
            "target_id": lead_id,
            "purpose": "联系客户",
            "operator_id": 1,
            "operator_role": "admin",
        },
    )
    assert resp.status_code == 403


def test_retention_config_and_cleanup(env):
    e = env()
    client = e["client"]

    resp = client.get("/api/zenan/compliance/retention")
    assert resp.status_code == 200
    data = resp.json()["data"]
    types = {item["data_type"]: item for item in data}
    assert types["customer_source"]["retention_days"] == 365
    assert types["customer_source"]["cleanup_supported"] is True
    assert types["lead"]["cleanup_supported"] is False

    # employee 不能改配置
    resp = client.put(
        "/api/zenan/compliance/retention/customer_source",
        json={"retention_days": 30, "operator_role": "employee", "operator_id": 7},
    )
    assert resp.status_code == 403

    # manager 可以改；admin 可以执行删除，manager 不行
    resp = client.put(
        "/api/zenan/compliance/retention/customer_source",
        json={"retention_days": 30, "operator_role": "manager", "operator_id": 2},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["retention_days"] == 30

    old_id = seed_source(e["app"], raw_content="旧文本 13800138000")
    new_id = seed_source(e["app"], raw_content="新文本 13900139000")
    session = e["app"].state.db.session()
    try:
        old = session.get(CustomerSource, old_id)
        old.create_time = datetime.now() - timedelta(days=60)
        session.commit()
    finally:
        session.close()

    # dry_run 只统计不删除
    resp = client.post(
        "/api/zenan/compliance/retention/cleanup",
        json={
            "dry_run": True,
            "data_types": ["customer_source"],
            "operator_role": "admin",
            "operator_id": 1,
        },
    )
    assert resp.status_code == 200, resp.text
    item = resp.json()["data"]["items"][0]
    assert item["matched"] >= 1
    assert item["deleted"] == 0

    # manager 不能真正删除
    resp = client.post(
        "/api/zenan/compliance/retention/cleanup",
        json={
            "dry_run": False,
            "data_types": ["customer_source"],
            "operator_role": "manager",
            "operator_id": 2,
        },
    )
    assert resp.status_code == 403

    # admin 真正删除：过期行没了，未过期行还在
    resp = client.post(
        "/api/zenan/compliance/retention/cleanup",
        json={
            "dry_run": False,
            "data_types": ["customer_source"],
            "operator_role": "admin",
            "operator_id": 1,
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["total_deleted"] >= 1

    session = e["app"].state.db.session()
    try:
        assert session.get(CustomerSource, old_id) is None
        assert session.get(CustomerSource, new_id) is not None
        rows = (
            session.query(ComplianceAccessLog)
            .filter(ComplianceAccessLog.action == "retention_cleanup")
            .all()
        )
        assert len(rows) >= 2
    finally:
        session.close()


def test_excel_export_row_is_masked():
    report = {
        "subject": {
            "subject_type_label": "意向客户",
            "subject_id": 1,
            "customer_name": "张三",
            "contact_info": "13800000000 / zhangsan@example.com",
        },
        "product_line": "新加坡国际",
        "result": {
            "eligibility_label": "符合",
            "match_score": 80,
            "match_label": "高",
            "rule": {"rule_name": "默认规则", "rule_version": "v1"},
            "matched_tracks": [
                {"track_name": "2+2", "sub_projects": [{"name": "新加坡国立"}]}
            ],
            "reasons": ["GPA 达标"],
            "missing_info": [],
        },
        "evidence": [
            {
                "field_label": "手机号",
                "field": "phone",
                "raw_text": "手机号：13800000000 邮箱 zhangsan@example.com",
            }
        ],
        "generated_at": "2026-12-19T00:00:00",
    }
    row = ReportService._export_row(report)
    assert "13800000000" not in str(row)
    assert "zhangsan@example.com" not in str(row)
    assert "138****0000" in row["contact_info"]
    assert "z***@example.com" in row["evidence_text"]


def test_mask_is_idempotent(env):
    e = env()
    source_id = seed_source(
        e["app"],
        raw_content="已脱敏 138****8000",
        parse_result={"fields": {"phone": {"value": "138****8000"}}},
    )
    resp = e["client"].get(f"/api/zenan/sources/{source_id}")
    assert resp.status_code == 200
    assert "138****8000" in resp.text
