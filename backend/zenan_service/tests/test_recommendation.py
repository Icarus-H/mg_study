"""M1-04 产品匹配与细分专业推荐测试。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import PotentialCustomerProfile, ProfileEvalSnapshot
from backend.zenan_service.services.profile_rule_service import sync_rules


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'recommendation_test.db').as_posix()}",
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


def test_catalog_list_and_detail(env):
    client = env()["client"]
    res = client.get("/api/zenan/recommendation/catalog")
    assert res.status_code == 200
    body = res.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["total"] == 2
    lines = {item["product_line"] for item in data["items"]}
    assert "新加坡国际本硕升学计划" in lines
    assert "中德精英人才共建计划" in lines

    detail = client.get("/api/zenan/recommendation/catalog/中德精英人才共建计划")
    assert detail.status_code == 200
    data = detail.json()["data"]
    assert data["country"] == "德国"
    assert len(data["tracks"]) >= 1
    track = next(iter(data["tracks"].values()))
    assert len(track["sub_projects"]) == 16

    bad = client.get("/api/zenan/recommendation/catalog/不存在的产品")
    assert bad.status_code == 400
    assert bad.json()["code"] == 4001


def test_recommend_static_external_hides_internal_dimensions(env):
    client = env()["client"]
    body = {
        "fields": {"age": 17, "education": "senior_high_graduated", "budget": 30},
        "stage": "potential",
        "top_n": 2,
        "view": "external",
    }
    res = client.post("/api/zenan/recommendation/recommend", json=body)
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["view"] == "external"
    assert data["catalog_version"]
    assert "warnings" not in data
    assert data["recommendations"], "应至少返回新加坡产品线推荐"
    top = data["recommendations"][0]
    assert top["product_line"] == "新加坡国际本硕升学计划"
    assert top["eligibility"] == "matched"
    assert top["recommended_tracks"]
    assert any(t["status"] == "matched" for t in top["recommended_tracks"])
    assert top["reasons"]
    # 外部视角不暴露原始画像维度、规则 id
    assert "dimensions" not in top
    assert "rule_id" not in top
    assert "missing_fields" not in top
    for track in top["recommended_tracks"]:
        assert "conditions" not in track

    internal_res = client.post(
        "/api/zenan/recommendation/recommend",
        json={**body, "view": "internal", "top_n": 2},
    )
    assert internal_res.status_code == 200
    internal_top = internal_res.json()["data"]["recommendations"][0]
    assert "dimensions" in internal_top
    assert internal_top["rule_id"] is not None


def test_recommend_filters_not_matched_and_product_lines(env):
    client = env()["client"]
    res = client.post(
        "/api/zenan/recommendation/recommend",
        json={
            "fields": {"age": 17, "education": "senior_high_graduated"},
            "product_lines": ["中德精英人才共建计划"],
            "include_not_matched": True,
        },
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert [item["product_line"] for item in data["recommendations"]] == ["中德精英人才共建计划"]
    assert data["recommendations"][0]["eligibility"] != "matched"

    bad = client.post(
        "/api/zenan/recommendation/recommend",
        json={"fields": {"age": 17}, "product_lines": ["不存在"]},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == 4001


def test_recommend_subject_does_not_write_snapshot_by_default(env):
    entry = env()
    app, client = entry["app"], entry["client"]
    session = app.state.db.session()
    try:
        potential = PotentialCustomerProfile(
            customer_name="测试学员", contact_info="13800001111", source_channel="customer_agent"
        )
        session.add(potential)
        session.commit()
        subject_id = int(potential.id)
    finally:
        session.close()

    res = client.post(
        "/api/zenan/recommendation/recommend",
        json={"subject_type": "potential", "subject_id": subject_id, "top_n": 1},
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["subject"] == {"subject_type": "potential", "subject_id": subject_id}
    assert data["recommendations"]

    session = app.state.db.session()
    try:
        assert session.query(ProfileEvalSnapshot).count() == 0
    finally:
        session.close()

    # 显式要求时才落评估快照
    res2 = client.post(
        "/api/zenan/recommendation/recommend",
        json={
            "subject_type": "potential",
            "subject_id": subject_id,
            "top_n": 1,
            "record_snapshot": True,
        },
    )
    assert res2.status_code == 200
    session = app.state.db.session()
    try:
        assert session.query(ProfileEvalSnapshot).count() == 1
    finally:
        session.close()


def test_recommend_validates_subject_pairing(env):
    client = env()["client"]
    bad = client.post(
        "/api/zenan/recommendation/recommend",
        json={"subject_type": "potential", "top_n": 1},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == 4001
