"""M1-05 测试：抽样复核、人工复核结论、误判样本集、自然语言规则修改与规则写操作。"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import (
    CustomerProfile,
    ProfileReview,
    ProfileRule,
    WriteOperationLog,
)
from backend.zenan_service.services.profile_rule_service import sync_rules


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'profile_review_test.db').as_posix()}",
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


def seed_formal(app, *, customer_name="复核测试", contact_info="13900000001") -> int:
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


def evaluate_snapshot(client, formal_id: int) -> dict:
    resp = client.post(
        "/api/zenan/profile/engine/evaluate",
        json={"subject_type": "formal", "subject_id": formal_id, "record_snapshot": True},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def preview_body(action_id: str, params: dict, **overrides) -> dict:
    body = {
        "action_id": action_id,
        "params": params,
        "conversation_id": "conv-review",
        "turn_id": "turn-1",
        "operator_id": 7,
        "operator_role": "manager",
        "reason": "测试业务原因",
        "user_message": "复核规则调整",
        "primary_model": "qwen-plus",
    }
    body.update(overrides)
    return body


def confirm_body(request_id: str, token: str, **overrides) -> dict:
    body = {
        "request_id": request_id,
        "confirm_token": token,
        "confirm_turn_id": "turn-2",
        "conversation_id": "conv-review",
        "operator_id": 7,
        "operator_role": "manager",
        "user_confirmation": "确认",
    }
    body.update(overrides)
    return body


def test_review_config_permissions_and_validation(env):
    e = env()
    client = e["client"]
    cfg = client.get("/api/zenan/profile/reviews/config").json()["data"]
    assert cfg["id"] == 1
    assert cfg["sample_mode"] == "random"

    # manager 可改
    resp = client.put(
        "/api/zenan/profile/reviews/config",
        json={
            "operator_id": 7,
            "operator_role": "manager",
            "enabled": True,
            "sample_rate": 0.2,
            "sample_mode": "mixed",
            "confidence_threshold": 0.55,
            "product_line": "中德精英人才共建计划",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["sample_rate"] == 0.2
    assert data["sample_mode"] == "mixed"
    assert data["confidence_threshold"] == 0.55
    assert data["product_line"] == "中德精英人才共建计划"
    assert data["updated_by"] == 7

    # team_leader 不能改配置
    resp = client.put(
        "/api/zenan/profile/reviews/config",
        json={"operator_id": 9, "operator_role": "team_leader", "sample_rate": 0.5},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 4030

    # 非法抽样比例
    resp = client.put(
        "/api/zenan/profile/reviews/config",
        json={"operator_id": 7, "operator_role": "manager", "sample_rate": 1.5},
    )
    assert resp.status_code == 400
    assert "sample_rate" in resp.json()["message"]


def test_sample_preview_apply_and_duplicate_skip(env):
    e = env()
    app, client = e["app"], e["client"]
    formal_id = seed_formal(app)
    result = evaluate_snapshot(client, formal_id)
    assert result.get("products")

    body = {
        "operator_id": 7,
        "operator_role": "manager",
        "limit": 20,
        "sample_mode": "random",
        "sample_rate": 1.0,
    }
    preview = client.post("/api/zenan/profile/reviews/sample/preview", json=body)
    assert preview.status_code == 200, preview.text
    pdata = preview.json()["data"]
    assert pdata["preview"] is True
    assert pdata["candidate_count"] >= 1
    cand = next(c for c in pdata["candidates"] if c["snapshot_id"] == result["snapshot_id"])
    assert cand["subject_type"] == "formal" and cand["subject_id"] == formal_id

    applied = client.post("/api/zenan/profile/reviews/sample/apply", json=body)
    assert applied.status_code == 200, applied.text
    adata = applied.json()["data"]
    assert adata["created_count"] >= 1
    created = next(c for c in adata["created"] if c["candidate"]["snapshot_id"] == result["snapshot_id"])
    review_id = created["review_id"]

    # 任务落库为 pending
    detail = client.get(f"/api/zenan/profile/reviews/{review_id}").json()["data"]
    assert detail["review_status"] == "pending"
    assert detail["snapshot_id"] == result["snapshot_id"]
    assert detail["auto_result_json"]["product_line"]

    # 同一 snapshot 再抽样会被跳过，不会重复建任务
    again = client.post("/api/zenan/profile/reviews/sample/preview", json=body).json()["data"]
    assert all(c["snapshot_id"] != result["snapshot_id"] for c in again["candidates"])
    assert again["skipped_existing"] >= 1

    # employee 不能做任务管理
    resp = client.post(
        "/api/zenan/profile/reviews/sample/preview",
        json={**body, "operator_id": 11, "operator_role": "employee"},
    )
    assert resp.status_code == 403


def test_manual_review_and_decision_via_write_ops(env):
    e = env()
    app, client = e["app"], e["client"]
    formal_id = seed_formal(app)

    created = client.post(
        "/api/zenan/profile/reviews",
        json={
            "subject_type": "formal",
            "subject_id": formal_id,
            "operator_id": 7,
            "operator_role": "manager",
        },
    )
    assert created.status_code == 200, created.text
    review = created.json()["data"]
    review_id = review["id"]
    assert review["review_status"] == "pending"
    product_line = review["product_line"]
    assert product_line

    # 同主体已有 pending 任务 → 冲突
    dup = client.post(
        "/api/zenan/profile/reviews",
        json={
            "subject_type": "formal",
            "subject_id": formal_id,
            "operator_id": 7,
            "operator_role": "manager",
        },
    )
    assert dup.status_code == 409

    # employee 不能提交复核结论
    denied = client.post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.review.decide",
            {
                "review_id": review_id,
                "review_decision": "approved",
                "review_note": "自动结果正确",
            },
            operator_id=11,
            operator_role="employee",
        ),
    )
    assert denied.status_code == 403

    # 改判必须带 override_result_json
    missing_override = client.post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.review.decide",
            {
                "review_id": review_id,
                "review_decision": "overridden",
                "review_note": "自动结果判错",
            },
            operator_id=9,
            operator_role="team_leader",
        ),
    )
    assert missing_override.status_code == 400
    assert "override_result_json" in missing_override.json()["message"]

    # 合法改判：preview → confirm → executed
    plan = client.post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.review.decide",
            {
                "review_id": review_id,
                "review_decision": "overridden",
                "review_note": "年龄条件误判，自动结果应为命中",
                "override_result_json": {
                    "product_line": product_line,
                    "override_eligibility": "matched",
                    "reason": "年龄 20 岁满足条件",
                },
            },
            operator_id=9,
            operator_role="team_leader",
        ),
    )
    assert plan.status_code == 200, plan.text
    pdata = plan.json()["data"]
    assert pdata["changes"]
    assert pdata["risk_level"] == "medium"
    confirmed = client.post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(
            pdata["request_id"], pdata["confirm_token"], operator_id=9, operator_role="team_leader"
        ),
    )
    assert confirmed.status_code == 200, confirmed.text
    cdata = confirmed.json()["data"]
    assert cdata["status"] == "executed"
    assert cdata["audit_status"] == "approved"

    detail = client.get(f"/api/zenan/profile/reviews/{review_id}").json()["data"]
    assert detail["review_status"] == "reviewed"
    assert detail["review_decision"] == "overridden"
    assert detail["is_misjudgment"] is True
    assert detail["reviewer_id"] == 9
    assert detail["reviewer_role"] == "team_leader"
    assert detail["override_result_json"]["override_eligibility"] == "matched"

    # 误判样本集可查（带改判详情）
    mis = client.get("/api/zenan/profile/reviews/misjudgments").json()["data"]
    ids = [item["id"] for item in mis["items"]]
    assert review_id in ids
    item = next(i for i in mis["items"] if i["id"] == review_id)
    assert item["auto_result_json"]
    assert item["override_result_json"]["reason"] == "年龄 20 岁满足条件"

    # 已处理的复核任务不能再次提交
    again = client.post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.review.decide",
            {
                "review_id": review_id,
                "review_decision": "approved",
                "review_note": "再次提交",
            },
        ),
    )
    assert again.status_code == 409

    # 写操作日志留存
    session = app.state.db.session()
    try:
        logs = session.query(WriteOperationLog).filter(
            WriteOperationLog.action_id == "profile.review.decide"
        ).all()
        assert len(logs) >= 1
        assert any(log.status == "executed" for log in logs)
    finally:
        session.close()


def test_rule_edit_draft_and_write_ops_update(env):
    e = env()
    app, client = e["app"], e["client"]
    formal_id = seed_formal(app)
    review = client.post(
        "/api/zenan/profile/reviews",
        json={
            "subject_type": "formal",
            "subject_id": formal_id,
            "operator_id": 7,
            "operator_role": "manager",
            "product_line": "中德精英人才共建计划",
        },
    ).json()["data"]
    review_id = review["id"]
    rule_id = review["rule_id"]
    assert rule_id

    # 读取当前规则，构造一条“把双元制年龄上限 35 改为 34”的结构化草案
    rule = client.get(f"/api/zenan/profile/rules/{rule_id}").json()["data"]
    proposed = copy.deepcopy(rule["rule_content"])
    proposed["tracks"][0]["conditions"][0]["value"] = [18, 34]

    # team_leader 不能修改规则 → 草案权限不足
    denied = client.post(
        f"/api/zenan/profile/reviews/{review_id}/rule-edit/draft",
        json={
            "operator_id": 9,
            "operator_role": "team_leader",
            "instruction": "把年龄上限改为 34",
            "proposed_rule_content": proposed,
        },
    )
    assert denied.status_code == 403

    draft = client.post(
        f"/api/zenan/profile/reviews/{review_id}/rule-edit/draft",
        json={
            "operator_id": 7,
            "operator_role": "manager",
            "instruction": "按复核意见把德国双元制年龄上限由 35 改为 34 岁",
            "proposed_rule_content": proposed,
        },
    )
    assert draft.status_code == 200, draft.text
    ddata = draft.json()["data"]
    assert ddata["ok"] is True
    assert ddata["validation"]["valid"] is True
    payload = ddata["write_ops_preview_payload"]
    assert payload["action_id"] == "profile.rule.update"
    assert payload["params"]["rule_id"] == rule_id

    # mock 模式自然语言（不传结构化草案）也能返回可校验草案
    mock_draft = client.post(
        f"/api/zenan/profile/reviews/{review_id}/rule-edit/draft",
        json={
            "operator_id": 7,
            "operator_role": "manager",
            "instruction": "把年龄上限改为 34",
        },
    ).json()["data"]
    assert mock_draft["ok"] is True
    assert mock_draft["mode"] == "mock"
    assert mock_draft["validation"]["valid"] is True

    # 规则修改必须走写操作网关 + 原因
    no_reason = client.post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.rule.update",
            payload["params"],
            reason="",
            user_message="修改规则",
        ),
    )
    assert no_reason.status_code == 400

    plan = client.post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "profile.rule.update",
            payload["params"],
            reason="人工复核发现年龄上限需由 35 调整为 34",
        ),
    )
    assert plan.status_code == 200, plan.text
    pdata = plan.json()["data"]
    assert pdata["target_table"] == "profile_rule"
    assert pdata["requires_reason"] is True
    assert any(
        change["field"] == "rule_content" for change in pdata["changes"]
    )
    confirmed = client.post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(pdata["request_id"], pdata["confirm_token"]),
    )
    assert confirmed.status_code == 200, confirmed.text
    cdata = confirmed.json()["data"]
    assert cdata["status"] == "executed"
    assert cdata["audit_status"] == "approved"

    updated = client.get(f"/api/zenan/profile/rules/{rule_id}").json()["data"]
    assert updated["rule_content"]["tracks"][0]["conditions"][0]["value"] == [18, 34]
    assert updated["rule_content"]["rule_version"] == "1.0.1"

    # 修改日志留存：before/after 可在 write_operation_log 查到
    session = app.state.db.session()
    try:
        log = session.query(WriteOperationLog).filter(
            WriteOperationLog.request_id == pdata["request_id"]
        ).one()
        assert log.status == "executed"
        assert log.action_id == "profile.rule.update"
        assert log.before_json["rule_content"]["tracks"][0]["conditions"][0]["value"] == [18, 35]
        assert log.after_json["rule_content"]["tracks"][0]["conditions"][0]["value"] == [18, 34]
    finally:
        session.close()
