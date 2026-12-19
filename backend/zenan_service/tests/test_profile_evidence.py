"""M1-03 二期测试：证据账本、自动绑定、人工锁定、合并、快照与缓存回写。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import (
    CustomerProfile,
    PotentialCustomerProfile,
    ProfileEvidence,
)
from backend.zenan_service.services.profile_rule_service import sync_rules


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'profile_evidence_test.db').as_posix()}",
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

    def _make(**overrides):
        settings = make_settings(tmp_path, **overrides)
        app = create_app(settings)
        sync_rules(app.state.db)
        entry = {"app": app, "client": TestClient(app), "settings": settings}
        created.append(entry)
        return entry

    yield _make
    for entry in created:
        entry["app"].state.db.close()


def preview_body(action_id: str, params: dict, **overrides) -> dict:
    body = {
        "action_id": action_id,
        "params": params,
        "conversation_id": "conv-1",
        "turn_id": "turn-1",
        "operator_id": 7,
        "operator_role": "manager",
        "reason": "测试业务原因",
        "user_message": "测试",
        "primary_model": "qwen-plus",
    }
    body.update(overrides)
    return body


def confirm_body(request_id: str, token: str, **overrides) -> dict:
    body = {
        "request_id": request_id,
        "confirm_token": token,
        "confirm_turn_id": "turn-2",
        "conversation_id": "conv-1",
        "operator_id": 7,
        "operator_role": "manager",
        "user_confirmation": "确认",
    }
    body.update(overrides)
    return body


def get_potential(app, potential_id: int) -> PotentialCustomerProfile | None:
    session = app.state.db.session()
    try:
        return session.get(PotentialCustomerProfile, potential_id)
    finally:
        session.close()


def get_formal(app, formal_id: int) -> CustomerProfile | None:
    session = app.state.db.session()
    try:
        return session.get(CustomerProfile, formal_id)
    finally:
        session.close()


def seed_formal(app, *, customer_name="张三", contact_info="13800000000") -> int:
    session = app.state.db.session()
    try:
        row = CustomerProfile(
            customer_name=customer_name,
            contact_info=contact_info,
            is_reviewed=0,
        )
        session.add(row)
        session.commit()
        return int(row.id)
    finally:
        session.close()


def ingest_text(client, content: str, **extra):
    body = {
        "content": content,
        "operator_id": "7",
        "auto_extract": True,
        **extra,
    }
    resp = client.post("/api/zenan/sources/text", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def source_detail(client, source_id: str) -> dict:
    resp = client.get(f"/api/zenan/sources/{source_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def test_extraction_auto_binds_potential_and_writes_evidence(env):
    e = env()
    data = ingest_text(
        e["client"],
        "姓名：张三\n手机号：13800000000",
        visitor_session_id="sess-1",
        source_channel="customer_agent",
    )
    parse_result = source_detail(e["client"], data["id"])["parse_result"]
    sync = parse_result["evidence_sync"]
    assert sync["written"] >= 2
    assert sync["subject_type"] == "potential"
    assert sync["source_prior"] == "agent_chat"
    potential = get_potential(e["app"], sync["subject_id"])
    assert potential is not None
    assert potential.visitor_session_id == "sess-1"
    assert potential.customer_name == "张三"
    assert potential.contact_info == "13800000000"

    resp = e["client"].get(
        "/api/zenan/profile/engine/evidence",
        params={"subject_type": "potential", "subject_id": potential.id},
    )
    body = resp.json()
    assert body["code"] == 0
    fields = {item["field_key"]: item for item in body["data"]["items"]}
    assert fields["name"]["value"] == "张三"
    assert fields["name"]["source_type"] == "agent_chat"
    assert fields["phone"]["value"] == "138****0000"
    # 落库时已回写画像缓存（维度分数等按引擎结构）
    assert isinstance(potential.dimension_scores, dict)


def test_manual_update_locks_value_and_survives_auto_extraction(env):
    e = env()
    data = ingest_text(
        e["client"],
        "姓名：张三\n手机号：13800000000",
        visitor_session_id="sess-2",
    )
    sync = source_detail(e["client"], data["id"])["parse_result"]["evidence_sync"]
    potential_id = sync["subject_id"]

    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": potential_id,
                "field_key": "name",
                "value": "张三丰",
            },
        ),
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()["data"]
    assert preview["status"] == "pending_confirm"
    assert preview["action_id"] == "profile.field.update"
    assert any(c["field"] == "value" for c in preview["changes"])

    resp = e["client"].post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(preview["request_id"], preview["confirm_token"]),
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()["data"]
    assert result["status"] == "executed"

    # 证据账本：employee_verified 行，带人工锁
    resp = e["client"].get(
        "/api/zenan/profile/engine/evidence",
        params={"subject_type": "potential", "subject_id": potential_id},
    )
    items = resp.json()["data"]["items"]
    manual = [i for i in items if i["source_type"] == "employee_verified"]
    assert len(manual) == 1
    assert manual[0]["value"] == "张三丰"
    assert manual[0]["is_manual_lock"] is True
    assert manual[0]["is_override"] is True

    # 主体评估：人工锁值优先
    resp = e["client"].post(
        "/api/zenan/profile/engine/evaluate",
        json={"subject_type": "potential", "subject_id": potential_id},
    )
    body = resp.json()
    assert body["code"] == 0, body
    assert body["data"]["fields"]["name"]["value"] == "张三丰"
    assert body["data"]["fields"]["name"]["locked"] is True
    assert body["data"]["subject"]["subject_id"] == potential_id
    assert body["data"]["snapshot_id"] > 0

    # 再来一条自动抽取把 name 改成 李四：不能覆盖人工锁值
    ingest_text(
        e["client"],
        "姓名：李四\n手机号：13800000000",
        visitor_session_id="sess-2",
    )
    resp = e["client"].post(
        "/api/zenan/profile/engine/evaluate",
        json={"subject_type": "potential", "subject_id": potential_id},
    )
    body = resp.json()["data"]
    assert body["fields"]["name"]["value"] == "张三丰"
    assert body["fields"]["name"]["locked"] is True

    # 快照端点能读到刚刚的两次评估
    resp = e["client"].get(
        "/api/zenan/profile/engine/snapshots",
        params={"subject_type": "potential", "subject_id": potential_id, "limit": 10},
    )
    snaps = resp.json()["data"]
    assert snaps["total"] >= 2
    assert snaps["items"][0]["result"]["fields"]["name"]["value"] == "张三丰"

    # 人工再次修改：旧员工证据解除锁定并 superseded，新值成为唯一锁
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": potential_id,
                "field_key": "name",
                "value": "王五",
            },
        ),
    )
    assert resp.status_code == 200, resp.text
    preview2 = resp.json()["data"]
    assert any("人工锁定值" in w for w in preview2["warnings"])
    resp = e["client"].post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(preview2["request_id"], preview2["confirm_token"]),
    )
    assert resp.json()["code"] == 0
    resp = e["client"].get(
        "/api/zenan/profile/engine/evidence",
        params={
            "subject_type": "potential",
            "subject_id": potential_id,
            "include_inactive": True,
        },
    )
    items = resp.json()["data"]["items"]
    manual = [i for i in items if i["source_type"] == "employee_verified"]
    active = [i for i in manual if i["status"] == "active"]
    assert len(active) == 1
    assert active[0]["value"] == "王五"
    assert all(not i["is_manual_lock"] for i in manual if i["status"] != "active")


def test_manual_update_permission_and_validation(env):
    e = env()
    data = ingest_text(e["client"], "姓名：张三\n手机号：13800000000", visitor_session_id="sess-3")
    potential_id = source_detail(e["client"], data["id"])["parse_result"]["evidence_sync"]["subject_id"]

    # 只读角色被拒
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": potential_id,
                "field_key": "name",
                "value": "张三丰",
            },
            operator_role="student",
        ),
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 4030

    # 非法字段
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": potential_id,
                "field_key": "no_such_field",
                "value": "x",
            },
        ),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001

    # 画像不存在
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": 9999,
                "field_key": "name",
                "value": "x",
            },
        ),
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == 4040

    # name 已是张三但尚未锁定：允许锁一次（同值+未锁）
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": potential_id,
                "field_key": "name",
                "value": "张三",
            },
        ),
    )
    assert resp.status_code == 200, resp.text
    lock_preview = resp.json()["data"]
    resp = e["client"].post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(lock_preview["request_id"], lock_preview["confirm_token"]),
    )
    assert resp.json()["code"] == 0
    # 同值+已锁 → 无需重复修改
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": potential_id,
                "field_key": "name",
                "value": "张三",
            },
        ),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001


def test_explicit_formal_extraction_writes_formal_cache(env):
    e = env()
    formal_id = seed_formal(e["app"], customer_name="", contact_info="")
    data = ingest_text(
        e["client"],
        "姓名：张三\n手机号：13800000000\n预算：5-8万/年",
        subject_type="formal",
        subject_id=formal_id,
    )
    sync = source_detail(e["client"], data["id"])["parse_result"]["evidence_sync"]
    assert sync["subject_type"] == "formal"
    assert sync["subject_id"] == formal_id
    assert sync["written"] >= 2
    formal = get_formal(e["app"], formal_id)
    assert formal.customer_name == "张三"
    assert formal.contact_info == "13800000000"
    assert formal.background_info.get("name") == "张三"

    resp = e["client"].get(
        "/api/zenan/profile/engine/evidence",
        params={"subject_type": "formal", "subject_id": formal_id},
    )
    assert resp.json()["data"]["total"] >= 2


def test_merge_potential_to_formal_through_write_ops(env):
    e = env()
    data = ingest_text(
        e["client"],
        "姓名：张三\n手机号：13800000000\n意向国家：德国",
        visitor_session_id="sess-4",
    )
    potential_id = source_detail(e["client"], data["id"])["parse_result"]["evidence_sync"]["subject_id"]
    # 正式画像晚于潜在画像创建（联系方式相同）
    formal_id = seed_formal(e["app"], customer_name="张三正式", contact_info="13800000000")

    # 候选列表
    resp = e["client"].get("/api/zenan/profile/engine/candidates", params={"potential_id": potential_id})
    body = resp.json()
    assert body["code"] == 0
    assert body["data"]["total"] == 1
    assert body["data"]["candidates"][0]["formal_profile_id"] == formal_id

    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.merge",
            {"potential_id": potential_id, "formal_profile_id": formal_id},
        ),
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()["data"]
    assert preview["status"] == "pending_confirm"
    assert preview["target_label"].startswith("潜在画像")
    resp = e["client"].post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(preview["request_id"], preview["confirm_token"]),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "executed"

    potential = get_potential(e["app"], potential_id)
    assert potential.formal_profile_id == formal_id
    formal = get_formal(e["app"], formal_id)
    # 证据复制到正式主体，并重算缓存
    assert formal.background_info.get("name") == "张三"
    assert formal.background_info.get("intended_country") == "德国"
    assert formal.matched_product is not None or formal.match_result is not None

    # 潜在主体 active 证据被标记 merged；正式主体获得 active 证据
    session = e["app"].state.db.session()
    try:
        rows = session.query(ProfileEvidence).filter_by(subject_type="potential", subject_id=potential_id).all()
        assert rows and all(r.status == "merged" for r in rows)
        formal_rows = session.query(ProfileEvidence).filter_by(subject_type="formal", subject_id=formal_id).all()
        assert len(formal_rows) >= len(rows)
        assert {r.field_key for r in formal_rows} >= {"name", "phone"}
    finally:
        session.close()

    # 已合并后：再次合并到同一正式画像被拒；已合并的潜在画像不能再手动改字段
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.merge",
            {"potential_id": potential_id, "formal_profile_id": formal_id},
        ),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001

    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.field.update",
            {
                "subject_type": "potential",
                "subject_id": potential_id,
                "field_key": "name",
                "value": "张三丰",
            },
        ),
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == 4090


def test_profile_write_permission_3a(env):
    """m04165 决策 3A：正式画像由关联 crm_lead 负责员工 + team_leader/manager/admin 可改；
    无关联 lead 的正式画像仅 manager/admin；潜在画像仅 manager/admin/team_leader。"""
    from backend.zenan_service.models import CrmLead

    e = env()
    data = ingest_text(e["client"], "姓名：张三\n手机号：13800000000", visitor_session_id="sess-5")
    potential_id = source_detail(e["client"], data["id"])["parse_result"]["evidence_sync"]["subject_id"]

    def preview(role, operator_id, subject_type, subject_id):
        return e["client"].post(
            "/api/zenan/write-ops/preview",
            json=preview_body(
                "profile.field.update",
                {
                    "subject_type": subject_type,
                    "subject_id": subject_id,
                    "field_key": "name",
                    "value": "李四",
                },
                operator_role=role,
                operator_id=operator_id,
            ),
        )

    # 潜在画像：employee 不行，team_leader 可以
    assert preview("employee", 7, "potential", potential_id).status_code == 403
    assert preview("team_leader", 7, "potential", potential_id).status_code == 200

    # 正式画像（无关联 crm_lead）：team_leader / employee 都不行，manager 可以
    formal_no_lead = seed_formal(e["app"], customer_name="无线索", contact_info="13900001111")
    assert preview("team_leader", 7, "formal", formal_no_lead).status_code == 403
    assert preview("employee", 7, "formal", formal_no_lead).status_code == 403
    assert preview("manager", 7, "formal", formal_no_lead).status_code == 200

    # 正式画像（关联 crm_lead，owner=7）：负责员工 7 可以，其他员工 8 不行
    formal = seed_formal(e["app"], customer_name="有线索", contact_info="13900002222")
    session = e["app"].state.db.session()
    try:
        session.add(
            CrmLead(
                customer_name="有线索",
                contact_info="13900002222",
                status="new",
                customer_profile_id=formal,
                owner_employee_id=7,
            )
        )
        session.commit()
    finally:
        session.close()
    assert preview("employee", 7, "formal", formal).status_code == 200
    assert preview("employee", 8, "formal", formal).status_code == 403
    assert preview("team_leader", 7, "formal", formal).status_code == 200
    assert preview("admin", 1, "formal", formal).status_code == 200
    assert preview("student", 7, "formal", formal).status_code == 403
