"""M1-09 效果统计与规则迭代测试：总览 / 按周 badcase / 规则回测。"""
from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import (
    CustomerProfile,
    ProfileReview,
    ProfileRule,
)
from backend.zenan_service.services.profile_rule_service import sync_rules

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'stats_test.db').as_posix()}",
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


def seed_formal(app, *, fields=None, customer_name="统计测试") -> int:
    session = app.state.db.session()
    try:
        row = CustomerProfile(
            customer_name=customer_name,
            contact_info="13900000002",
            background_info={"fields": fields or {}},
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


def seed_review(
    app,
    *,
    subject_id: int = 1,
    product_line: str = "新加坡国际本硕升学计划",
    decision: str = "overridden",
    is_misjudgment: bool = True,
    reviewed_at: datetime | None = None,
    note: str = "改判说明",
) -> int:
    session = app.state.db.session()
    try:
        row = ProfileReview(
            subject_type="formal",
            subject_id=subject_id,
            product_line=product_line,
            auto_result_json={"product_line": product_line, "eligibility": "matched"},
            override_result_json={"override_eligibility": "not_matched"},
            review_status="reviewed",
            review_decision=decision,
            review_note=note,
            is_misjudgment=is_misjudgment,
            reviewer_id=7,
            reviewer_role="manager",
            reviewed_at=reviewed_at or datetime.now(),
        )
        session.add(row)
        session.commit()
        return int(row.id)
    finally:
        session.close()


def load_rule(relative: str) -> dict:
    return json.loads((RULES_DIR / relative).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 总览
# ---------------------------------------------------------------------------
def test_overview_metrics(env):
    e = env()
    app, client = e["app"], e["client"]

    matched_id = seed_formal(
        app,
        fields={"age": 16, "education": "junior_high_graduated"},
        customer_name="初中毕业",
    )
    senior_id = seed_formal(
        app,
        fields={"age": 18, "education": "senior_high_graduated"},
        customer_name="高中毕业",
    )
    rejected_id = seed_formal(
        app,
        fields={"age": 50, "education": "junior_high_graduated"},
        customer_name="超龄",
    )
    for formal_id in (matched_id, senior_id, rejected_id):
        evaluate_snapshot(client, formal_id)

    # 同主体再评估一次：处理量增加但符合率口径仍取最新一条
    evaluate_snapshot(client, rejected_id)

    seed_review(app, is_misjudgment=True, decision="overridden")
    seed_review(app, is_misjudgment=False, decision="approved", note="通过")

    resp = client.get("/api/zenan/stats/overview")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]

    assert data["processing"]["evaluations"] == 4
    assert data["processing"]["subjects"] == 3
    assert data["processing"]["rules_enabled"] == 2

    match = data["match"]
    assert match["basis"] == "latest_snapshot_per_subject"
    assert match["total_products"] == 6  # 3 主体 × 2 条产品线
    # 初中毕业(16) 命中新加坡 2+2；高中毕业(18) 同时命中新加坡 0.5/1+2 与中德双元制；超龄(50) 都不命中
    assert match["matched"] == 3
    assert match["match_rate"] == pytest.approx(0.5)
    assert match["eligibility"]["not_matched"] == 3
    by_line = {item["product_line"]: item for item in match["by_product_line"]}
    assert by_line["新加坡国际本硕升学计划"]["evaluations"] == 3
    assert by_line["新加坡国际本硕升学计划"]["matched"] == 2
    assert by_line["中德精英人才共建计划"]["evaluations"] == 3
    assert by_line["中德精英人才共建计划"]["matched"] == 1

    fm = data["field_missing"]
    assert fm["fields_considered"] == 22
    assert fm["subjects"] == 3
    assert fm["slots"] == 66
    assert 0 < fm["missing_slots"] < 66
    assert len(fm["by_field"]) == 22
    by_field = {item["field"]: item for item in fm["by_field"]}
    assert by_field["age"]["missing"] == 0
    assert by_field["phone"]["missing"] == 3

    mo = data["manual_override"]
    assert mo["reviewed"] == 2
    assert mo["decisions"] == {"approved": 1, "overridden": 1, "rejected": 0}
    assert mo["override_rate"] == pytest.approx(0.5)
    assert mo["misjudgment_count"] == 1
    assert mo["misjudgment_rate"] == pytest.approx(0.5)

    triggers = {item["product_line"]: item for item in data["rule_triggers"]}
    assert set(triggers) >= {"新加坡国际本硕升学计划", "中德精英人才共建计划"}
    assert triggers["新加坡国际本硕升学计划"]["eligibility"]["matched"] >= 2

    # 产品线过滤
    filtered = client.get(
        "/api/zenan/stats/overview",
        params={"product_line": "新加坡国际本硕升学计划"},
    ).json()["data"]
    assert filtered["match"]["total_products"] == 3
    assert all(
        item["product_line"] == "新加坡国际本硕升学计划"
        for item in filtered["match"]["by_product_line"]
    )

    # 未来区间无数据
    empty = client.get(
        "/api/zenan/stats/overview", params={"start_date": "2099-01-01"}
    ).json()["data"]
    assert empty["processing"]["evaluations"] == 0
    assert empty["match"]["match_rate"] == 0.0
    assert empty["field_missing"]["missing_rate"] == 0.0

    # 非法日期
    bad = client.get("/api/zenan/stats/overview", params={"start_date": "bad-date"})
    assert bad.status_code == 400
    assert bad.json()["code"] == 4001

    bad_order = client.get(
        "/api/zenan/stats/overview",
        params={"start_date": "2026-12-20", "end_date": "2026-12-01"},
    )
    assert bad_order.status_code == 400


# ---------------------------------------------------------------------------
# 按周 badcase
# ---------------------------------------------------------------------------
def test_badcases_weekly(env):
    e = env()
    app, client = e["app"], e["client"]

    seed_review(app, subject_id=1, is_misjudgment=True, reviewed_at=datetime(2026, 12, 15, 9, 0))
    seed_review(app, subject_id=2, is_misjudgment=True, reviewed_at=datetime(2026, 12, 8, 9, 0))
    seed_review(app, subject_id=3, is_misjudgment=False, decision="approved", reviewed_at=datetime(2026, 12, 15, 10, 0))

    resp = client.get(
        "/api/zenan/stats/badcases",
        params={"weeks": 3, "end_date": "2026-12-18"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["weeks"] == 3
    assert data["window"] == {"start_date": "2026-11-30", "end_date": "2026-12-18"}
    assert data["total"] == 2
    by_week = {item["week"]: item for item in data["weekly"]}
    assert [item["week"] for item in data["weekly"]] == [
        "2026-W49",
        "2026-W50",
        "2026-W51",
    ]
    assert by_week["2026-W50"]["count"] == 1
    assert by_week["2026-W51"]["count"] == 1
    assert len(by_week["2026-W51"]["items"]) == 1
    item = by_week["2026-W51"]["items"][0]
    assert item["review_decision"] == "overridden"
    assert item["auto_summary"]["eligibility"] == "matched"
    assert item["override_result_json"]["override_eligibility"] == "not_matched"

    filtered = client.get(
        "/api/zenan/stats/badcases",
        params={
            "weeks": 3,
            "end_date": "2026-12-18",
            "product_line": "新加坡国际本硕升学计划",
        },
    ).json()["data"]
    assert filtered["total"] == 2

    none = client.get(
        "/api/zenan/stats/badcases",
        params={"weeks": 3, "end_date": "2026-12-18", "product_line": "不存在产品线"},
    ).json()["data"]
    assert none["total"] == 0
    assert all(week["count"] == 0 for week in none["weekly"])


# ---------------------------------------------------------------------------
# 规则回测
# ---------------------------------------------------------------------------
def test_backtest_rule_content(env):
    e = env()
    app, client = e["app"], e["client"]

    for fields in (
        {"age": 16, "education": "junior_high_graduated"},
        {"age": 18, "education": "senior_high_graduated"},
        {"age": 50, "education": "junior_high_graduated"},
    ):
        formal_id = seed_formal(app, fields=fields)
        evaluate_snapshot(client, formal_id)

    rule_file = load_rule("singapore_international.json")
    candidate = copy.deepcopy(rule_file["rule_content"])
    # 把 2+2 通道年龄上限从 16 改成 17：16 岁初中毕业那条应由 matched 变为 not_matched
    candidate["tracks"][0]["conditions"][0]["value"] = [17, 18]

    resp = client.post(
        "/api/zenan/stats/backtest",
        json={"rule_content": candidate, "product_line": "新加坡国际本硕升学计划"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["rule"]["product_line"] == "新加坡国际本硕升学计划"
    assert data["snapshots"] == 3
    assert data["evaluated"] == 3
    assert data["skipped"] == 0
    assert data["matched_before"] == 2
    assert data["matched_after"] == 1
    assert data["changed"] >= 1
    assert data["eligibility_transitions"].get("matched->not_matched", 0) >= 1
    assert data["matched_rate_before"] == pytest.approx(round(2 / 3, 4))
    assert data["matched_rate_after"] == pytest.approx(round(1 / 3, 4))
    assert any(
        sample["before"]["eligibility"] == "matched"
        and sample["after"]["eligibility"] == "not_matched"
        for sample in data["samples"]
    )

    # 用规则库里现有规则回测：结果不应变化
    rules = client.get("/api/zenan/profile/rules", params={"status": 1}).json()["data"][
        "items"
    ]
    sg_rule = next(
        r for r in rules if r["product_line"] == "新加坡国际本硕升学计划"
    )
    same = client.post(
        "/api/zenan/stats/backtest",
        json={"rule_id": sg_rule["id"]},
    ).json()["data"]
    assert same["evaluated"] == 3
    assert same["matched_before"] == same["matched_after"] == 2
    assert same["changed"] == 0

    # 非法规则
    invalid = copy.deepcopy(rule_file["rule_content"])
    invalid["tracks"] = []
    bad = client.post(
        "/api/zenan/stats/backtest",
        json={"rule_content": invalid},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == 4001
    assert "规则校验失败" in bad.json()["message"]

    # rule_id 不存在
    missing = client.post("/api/zenan/stats/backtest", json={"rule_id": 999999})
    assert missing.status_code == 404

    # 参数缺失
    empty = client.post("/api/zenan/stats/backtest", json={})
    assert empty.status_code == 400


def test_health_reports_stats_enabled(env):
    e = env()
    data = e["client"].get("/health").json()["data"]
    assert data["effect_stats"] == "enabled"
