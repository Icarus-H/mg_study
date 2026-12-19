"""M1-03 用户画像规则引擎测试：硬门槛四态 / 置信度 / 维度 / 适配分 / 规则同步 / 接口。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.db import Database
from backend.zenan_service.main import create_app
from backend.zenan_service.models import ProfileRule
from backend.zenan_service.services.profile_dimensions import DIMENSION_KEYS, SOURCE_PRIORS
from backend.zenan_service.services.profile_engine import (
    compute_field_states,
    derive_dimensions,
    evaluate_eligibility,
    evaluate_profile,
    validate_rule_content,
    validate_score_model,
)
from backend.zenan_service.services.profile_rule_service import (
    ProfileRuleService,
    sync_rules,
    validate_rule_payload,
)

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"
SG = "新加坡国际本硕升学计划"
DE = "中德精英人才共建计划"


def load_rules() -> list[dict]:
    rules = []
    for index, path in enumerate(sorted(RULES_DIR.glob("*.json")), start=1):
        payload = json.loads(path.read_text(encoding="utf-8"))
        content = payload["rule_content"]
        rules.append(
            {
                "id": index,
                "product_line": content["product_line"],
                "rule_name": payload["rule_name"],
                "rule_content": content,
                "match_prompt": payload.get("match_prompt"),
                "priority": payload.get("priority", 0),
            }
        )
    return rules


def rule_of(rules: list[dict], product_line: str) -> dict:
    return next(rule for rule in rules if rule["product_line"] == product_line)


def eval_one(rule: dict, fields: dict, *, stage: str = "potential") -> dict:
    result = evaluate_profile(
        fields=fields,
        rules=[rule],
        product_lines=[rule["product_line"]],
        stage=stage,
    )
    return result["products"][0]


def matched_track_ids(product: dict) -> list[str]:
    return [t["id"] for t in product["tracks"] if t.get("status") == "matched"]


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'profile_test.db').as_posix()}",
        data_dir=tmp_path / "data",
        db_fallback_to_sqlite=True,
    )
    # 旧用例在隔离 SQLite 中验证业务规则；鉴权开关由 test_auth.py 单独覆盖。
    base.setdefault("auth_required", False)
    base.update(overrides)
    return Settings(**base)


# ---------------------------------------------------------------------------
# 规则文件
# ---------------------------------------------------------------------------
def test_rule_files_are_valid():
    rules = load_rules()
    assert {rule["product_line"] for rule in rules} == {SG, DE}
    for rule in rules:
        content = rule["rule_content"]
        assert validate_rule_content(content) == []
        assert validate_score_model(content.get("score_model")) == []
        assert content["schema_version"] == 2
    sg_tracks = {t["id"] for t in rule_of(rules, SG)["rule_content"]["tracks"]}
    assert sg_tracks == {"sg_2plus2", "sg_05plus2", "sg_66_96", "sg_topup", "sg_master"}
    de_tracks = rule_of(rules, DE)["rule_content"]["tracks"]
    assert len(de_tracks) == 1 and len(de_tracks[0]["sub_projects"]) == 16


# ---------------------------------------------------------------------------
# 硬门槛四态
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "age, education, track_id",
    [
        (14, "初中毕业", "sg_2plus2"),
        (16, "初中毕业", "sg_2plus2"),
        (17, "高二在读", "sg_05plus2"),
        (19, "高中毕业", "sg_05plus2"),
        (17, "中专在读", "sg_66_96"),
        (25, "专科毕业", "sg_topup"),
        (30, "本科毕业", "sg_master"),
    ],
)
def test_singapore_track_boundaries(age: int, education: str, track_id: str):
    product = eval_one(rule_of(load_rules(), SG), {"age": age, "education": education})
    assert product["eligibility"] == "matched"
    assert track_id in matched_track_ids(product)


@pytest.mark.parametrize(
    "age, education",
    [(20, "高中毕业"), (20, "初中毕业"), (17, "专科在读")],
)
def test_singapore_not_matched(age: int, education: str):
    product = eval_one(rule_of(load_rules(), SG), {"age": age, "education": education})
    assert product["eligibility"] == "not_matched"
    assert product["fit_score"] is None


@pytest.mark.parametrize(
    "age, education, eligible",
    [
        (17, "高中毕业", False),
        (18, "高中毕业", True),
        (35, "高中毕业", True),
        (36, "高中毕业", False),
        (20, "初中毕业", False),
    ],
)
def test_germany_boundaries(age: int, education: str, eligible: bool):
    product = eval_one(rule_of(load_rules(), DE), {"age": age, "education": education})
    assert product["eligibility"] == ("matched" if eligible else "not_matched")


def test_missing_fields_is_needs_info():
    rules = load_rules()
    result = evaluate_profile(fields={"intended_country": "新加坡"}, rules=rules)
    for product in result["products"]:
        assert product["eligibility"] == "needs_info"
        assert {"age", "education"} <= set(product["missing_fields"])
        assert product["fit_score"] is None


def test_legacy_flat_rule_is_unknown():
    flat = {"min_age": 15, "max_age": 28, "education": ["初中毕业"]}
    field_state = compute_field_states({"age": 15}, None)["fields"]
    result = evaluate_eligibility(flat, field_state)
    assert result["eligibility"] == "unknown"
    assert "旧版扁平规则" in result["reasons"][0]


def test_multiple_enabled_rules_is_unknown():
    rule = rule_of(load_rules(), SG)
    second = dict(rule, id=99, rule_name="重复规则")
    result = evaluate_profile(
        fields={"age": 15, "education": "初中毕业"},
        rules=[rule, second],
        product_lines=[SG],
    )
    product = result["products"][0]
    assert product["eligibility"] == "unknown"
    assert "2 条启用规则" in product["reasons"][0]


def test_no_rule_is_unknown():
    result = evaluate_profile(fields={"age": 15}, rules=[], product_lines=[SG])
    product = result["products"][0]
    assert product["eligibility"] == "unknown"
    assert "未找到启用规则" in product["reasons"][0]


# ---------------------------------------------------------------------------
# 置信度
# ---------------------------------------------------------------------------
def test_fields_only_confidence_is_source_prior():
    result = compute_field_states({"age": 15}, None, source_type="agent_chat")
    assert result["fields"]["age"]["confidence"] == SOURCE_PRIORS["agent_chat"]

    result = compute_field_states({"age": 15}, None, source_type="employee_verified")
    assert result["fields"]["age"]["confidence"] == SOURCE_PRIORS["employee_verified"]


def test_unknown_source_type_falls_back_to_half_with_warning():
    result = compute_field_states({"age": 15}, None, source_type="weird")
    assert result["fields"]["age"]["confidence"] == 0.5
    assert any(w["code"] == "unknown_source_type" for w in result["warnings"])


def test_two_sources_noisy_or_capped():
    result = compute_field_states(
        None,
        [
            {"field_key": "age", "value": "15", "source_type": "agent_chat", "source_ref": "m1"},
            {"field_key": "age", "value": "15", "source_type": "employee_verified", "source_ref": "s1"},
        ],
    )
    state = result["fields"]["age"]
    assert state["confidence"] == 0.99
    assert state["locked"] is True
    assert state["locked_by"] == "employee"


def test_same_source_ref_is_deduped():
    result = compute_field_states(
        None,
        [
            {"field_key": "age", "value": "15", "source_type": "agent_chat", "source_ref": "m1"},
            {"field_key": "age", "value": "15", "source_type": "agent_chat", "source_ref": "m1"},
        ],
    )
    assert result["fields"]["age"]["confidence"] == pytest.approx(SOURCE_PRIORS["agent_chat"])


def test_conflicting_sources_are_downweighted_for_review():
    result = compute_field_states(
        None,
        [
            {"field_key": "age", "value": "15", "source_type": "agent_chat", "source_ref": "m1"},
            {"field_key": "age", "value": "16", "source_type": "agent_chat", "source_ref": "m2"},
        ],
    )
    state = result["fields"]["age"]
    assert state["needs_review"] is True
    assert state["confidence"] == pytest.approx(0.4875)
    assert len(state["candidates"]) == 2


def test_employee_lock_wins_conflict():
    result = compute_field_states(
        None,
        [
            {"field_key": "age", "value": "18", "source_type": "employee_verified", "source_ref": "s1"},
            {"field_key": "age", "value": "16", "source_type": "agent_chat", "source_ref": "m2"},
        ],
    )
    state = result["fields"]["age"]
    assert state["value"] == 18
    assert state["locked"] is True
    assert state["confidence"] == pytest.approx(0.98)


def test_volatile_field_decays_with_time():
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    observed = (now - timedelta(days=180)).isoformat()
    result = compute_field_states(
        None,
        [
            {
                "field_key": "budget",
                "value": "30-50万",
                "source_type": "agent_chat",
                "source_ref": "b1",
                "observed_at": observed,
            }
        ],
        source_type="agent_chat",
        now=now,
    )
    assert result["fields"]["budget"]["confidence"] == pytest.approx(0.1625)


# ---------------------------------------------------------------------------
# 维度
# ---------------------------------------------------------------------------
def test_dimension_derivations():
    field_state = compute_field_states(
        {
            "budget": "30-50万",
            "language_ability": "中等",
            "ielts": "6.5",
            "timeline": "今年入学",
            "core_demand": "想就业",
        },
        None,
        source_type="agent_chat",
    )["fields"]
    dims = derive_dimensions(field_state)
    assert dims["economic_base"]["score"] == pytest.approx(0.75)
    assert dims["english_ability"]["score"] == pytest.approx(0.7)
    assert dims["urgency"]["score"] == pytest.approx(0.9)
    assert dims["employment_demand"]["score"] == pytest.approx(1.0)
    assert dims["employment_demand"]["confidence"] == pytest.approx(0.6175)


def test_llm_only_dimension_discount_and_merge():
    dims = derive_dimensions({}, {"hands_on": 0.7, "abroad_intent": 0.6})
    assert dims["hands_on"]["score"] == pytest.approx(0.7)
    assert dims["hands_on"]["confidence"] == pytest.approx(0.4)

    field_state = compute_field_states({"intended_country": "德国"}, None)["fields"]
    merged = derive_dimensions(field_state, {"abroad_intent": 0.6})
    assert merged["abroad_intent"]["score"] is not None
    assert len(merged["abroad_intent"]["sources"]) == 2


# ---------------------------------------------------------------------------
# 适配分与层级
# ---------------------------------------------------------------------------
def _synthetic_rule(**score_model_overrides) -> dict:
    score_model = {
        "dimensions": [
            {"key": "economic_base", "weight": 3},
            {"key": "abroad_intent", "weight": 1},
        ],
        "min_coverage": 0.5,
        "confidence_floor": 0.5,
        "tier_thresholds": {"high": 80, "medium": 60},
    }
    score_model.update(score_model_overrides)
    return {
        "id": 1,
        "product_line": "测试产品线",
        "rule_name": "测试规则",
        "rule_content": {
            "schema_version": 2,
            "product_line": "测试产品线",
            "rule_version": "1.0.0",
            "tracks": [
                {
                    "id": "t1",
                    "name": "测试通道",
                    "conditions": [{"field": "age", "op": "between", "value": [18, 25]}],
                }
            ],
            "score_model": score_model,
        },
    }


def test_fit_score_weight_normalization_and_medium_tier():
    rule = _synthetic_rule()
    product = eval_one(rule, {"age": 20, "budget": "30-50万", "intended_country": "德国"})
    assert product["eligibility"] == "matched"
    # (3*0.75 + 1*0.85) / 4 = 0.775
    assert product["fit_score"] == pytest.approx(77.5)
    assert product["coverage"] == pytest.approx(1.0)
    assert product["fit_confidence"] == pytest.approx(0.6175)
    assert product["tier"] == "medium"


def test_missing_dimension_not_in_denominator():
    rule = _synthetic_rule(confidence_floor=0.45)
    product = eval_one(rule, {"age": 20, "budget": "30-50万"})
    assert product["fit_score"] == pytest.approx(75.0)
    assert product["coverage"] == pytest.approx(0.75)
    assert product["fit_confidence"] == pytest.approx(0.4631)
    assert product["tier"] == "medium"
    assert "abroad_intent" in product["missing_dimensions"]
    assert product["next_questions"]


def test_low_coverage_is_insufficient():
    rule = _synthetic_rule(min_coverage=0.8)
    product = eval_one(rule, {"age": 20, "budget": "30-50万"})
    assert product["tier"] == "insufficient"
    assert product["fit_score"] is not None


def test_low_confidence_is_review():
    rule = _synthetic_rule(confidence_floor=0.9)
    product = eval_one(rule, {"age": 20, "budget": "30-50万", "intended_country": "德国"})
    assert product["tier"] == "review"


def test_high_and_low_tiers():
    rule = _synthetic_rule()
    high = eval_one(rule, {"age": 20, "budget": "50万以上", "intended_country": "德国"})
    assert high["fit_score"] == pytest.approx(88.75)
    assert high["tier"] == "high"

    low = eval_one(rule, {"age": 20, "budget": "10万以下", "intended_country": "德国"})
    assert low["fit_score"] == pytest.approx(51.25)
    assert low["tier"] == "low"


def test_not_matched_has_no_fit_score():
    rule = _synthetic_rule()
    product = eval_one(rule, {"age": 30, "budget": "30-50万"})
    assert product["eligibility"] == "not_matched"
    assert product["fit_score"] is None


def test_stage_echoed_as_formal():
    result = evaluate_profile(
        fields={"age": 15, "education": "初中毕业"},
        rules=load_rules(),
        stage="formal",
        product_lines=[SG],
    )
    assert result["stage"] == "formal"
    assert result["products"][0]["stage"] == "formal"


# ---------------------------------------------------------------------------
# 规则校验与同步
# ---------------------------------------------------------------------------
def test_validate_rule_payload_rejects_bad_rule():
    bad = {"schema_version": 2, "product_line": "X", "tracks": []}
    result = validate_rule_payload(bad, priority=1)
    assert result["valid"] is False
    assert any("tracks" in err for err in result["errors"])

    mismatch = validate_rule_payload(
        {**bad, "tracks": [{"id": "t", "name": "t", "conditions": [{"field": "age", "op": "gte", "value": 18}]}]},
        product_line="Y",
    )
    assert mismatch["valid"] is False
    assert any("不一致" in err for err in mismatch["errors"])

    valid = validate_rule_payload(load_rules()[0]["rule_content"], product_line=load_rules()[0]["product_line"])
    assert valid["valid"] is True


def test_sync_is_idempotent_and_disables_legacy(tmp_path: Path):
    db = Database(make_settings(tmp_path))
    db.init()
    session = db.session()
    legacy = ProfileRule(
        product_line=SG,
        rule_name="旧扁平规则",
        rule_content={"min_age": 15, "max_age": 28},
        priority=10,
        status=1,
    )
    session.add(legacy)
    other_legacy = ProfileRule(
        product_line="旧产品线",
        rule_name="其他旧扁平规则",
        rule_content={"min_age": 18},
        priority=1,
        status=1,
    )
    session.add(other_legacy)
    session.commit()
    legacy_id = legacy.id
    other_legacy_id = other_legacy.id
    session.close()

    first = sync_rules(db)
    assert sorted(item["product_line"] for item in first["inserted"]) == sorted([SG, DE])
    assert {item["id"] for item in first["disabled"]} == {legacy_id, other_legacy_id}

    session = db.session()
    legacy_row = session.get(ProfileRule, legacy_id)
    assert legacy_row.status == 0
    session.close()

    second = sync_rules(db)
    assert second["inserted"] == []
    assert second["disabled"] == []
    assert len(second["updated"]) == 2

    service = ProfileRuleService(db)
    enabled = service.enabled_rules()
    assert sorted(r["product_line"] for r in enabled) == sorted([SG, DE])
    assert all(r["rule_content"]["schema_version"] == 2 for r in enabled)
    assert all(r["match_prompt"] for r in enabled)
    disabled = service.list_rules(status=0)
    assert any(r["id"] == legacy_id for r in disabled)
    db.close()


def test_sync_rejects_invalid_file(tmp_path: Path):
    bad_dir = tmp_path / "bad_rules"
    bad_dir.mkdir()
    (bad_dir / "broken.json").write_text("{not json", encoding="utf-8")
    db = Database(make_settings(tmp_path))
    with pytest.raises(ValueError, match="规则校验失败"):
        sync_rules(db, bad_dir)
    db.close()


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------
@pytest.fixture()
def client(tmp_path: Path):
    app = create_app(make_settings(tmp_path))
    db = app.state.db
    sync_rules(db)
    with TestClient(app) as test_client:
        yield test_client
    db.close()


def test_dimensions_endpoint(client: TestClient):
    res = client.get("/api/zenan/profile/dimensions")
    assert res.status_code == 200
    body = res.json()
    assert body["code"] == 0
    data = body["data"]
    assert len(data["dimensions"]) == 14
    assert data["catalog_version"] == "dim-2026-12-18-v1"
    assert "employee_verified" in data["source_priors"]
    assert SG in data["product_score_models"]


def test_dimensions_preview_endpoint(client: TestClient):
    res = client.post(
        "/api/zenan/profile/dimensions/preview",
        json={"fields": {"budget": "30-50万", "intended_country": "新加坡"}},
    )
    assert res.status_code == 200
    data = res.json()["data"]
    dims = {item["key"]: item for item in data["dimensions"]}
    assert len(data["dimensions"]) == len(DIMENSION_KEYS)
    assert dims["economic_base"]["score"] == pytest.approx(0.75)
    assert dims["abroad_intent"]["score"] == pytest.approx(0.85)
    assert data["portrait_confidence"] > 0

    bad = client.post(
        "/api/zenan/profile/dimensions/preview",
        json={"fields": {"age": 15}, "source_type": "weird"},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == 4001


def test_engine_evaluate_endpoint(client: TestClient):
    payload = {
        "stage": "potential",
        "fields": {
            "age": 15,
            "education": "初中毕业",
            "budget": "30-50万",
            "intended_country": "新加坡",
            "core_demand": "想出国留学",
            "language_ability": "中等",
        },
    }
    res = client.post("/api/zenan/profile/engine/evaluate", json=payload)
    assert res.status_code == 200
    body = res.json()
    assert body["code"] == 0
    data = body["data"]
    assert len(data["dimensions"]) == 14
    assert data["stage"] == "potential"
    products = {item["product_line"]: item for item in data["products"]}
    assert set(products) == {SG, DE}
    sg = products[SG]
    assert sg["eligibility"] == "matched"
    assert sg["eligibility_label"] == "符合"
    assert sg["fit_score"] is not None
    assert sg["tier"] == "review"
    assert sg["rule_version"] == "1.0.0"

    only = client.post(
        "/api/zenan/profile/engine/evaluate",
        json={**payload, "product_lines": [SG]},
    )
    assert [item["product_line"] for item in only.json()["data"]["products"]] == [SG]

    bad = client.post("/api/zenan/profile/engine/evaluate", json={"stage": "unknown"})
    assert bad.status_code == 400
    assert bad.json()["code"] == 4001

    bad_source = client.post(
        "/api/zenan/profile/engine/evaluate",
        json={"fields": {"age": 15}, "source_type": "weird"},
    )
    assert bad_source.status_code == 400
    assert bad_source.json()["code"] == 4001


def test_rules_endpoints(client: TestClient):
    res = client.get("/api/zenan/profile/rules", params={"status": 1})
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["total"] == 2
    assert {item["product_line"] for item in data["items"]} == {SG, DE}

    filtered = client.get("/api/zenan/profile/rules", params={"product_line": SG})
    assert [item["product_line"] for item in filtered.json()["data"]["items"]] == [SG]

    rule_id = data["items"][0]["id"]
    detail = client.get(f"/api/zenan/profile/rules/{rule_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["id"] == rule_id
    assert detail.json()["data"]["rule_content"]["schema_version"] == 2

    missing = client.get("/api/zenan/profile/rules/999999")
    assert missing.status_code == 404
    assert missing.json()["code"] == 4040


def test_rule_validate_endpoint(client: TestClient):
    content = rule_of(load_rules(), SG)["rule_content"]
    ok = client.post(
        "/api/zenan/profile/rules/validate",
        json={"rule_content": content, "product_line": SG, "rule_name": "测试"},
    )
    assert ok.status_code == 200
    assert ok.json()["data"]["valid"] is True

    bad = client.post(
        "/api/zenan/profile/rules/validate",
        json={"rule_content": {"schema_version": 2, "product_line": SG}},
    )
    assert bad.status_code == 200
    result = bad.json()["data"]
    assert result["valid"] is False
    assert result["errors"]
