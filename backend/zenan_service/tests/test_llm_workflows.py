"""EX-06~EX-09 LLM 增强通道测试：客户端解析、失败降级、接入报告/查询/录入/维度判断、DSL 结构。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import CrmLead, CustomerProfile, SysUser
from backend.zenan_service.services.audit_dify_client import AuditModelResult
from backend.zenan_service.services.audit_service import AuditService
from backend.zenan_service.services.lead_intake_client import (
    DifyLeadIntakeClient,
    LeadIntakeResult,
    sanitize_lead_intake,
)
from backend.zenan_service.services.lead_query_client import (
    DifyLeadQueryClient,
    LeadQueryParseResult,
    sanitize_query_parse,
)
from backend.zenan_service.services.lead_service import LeadService
from backend.zenan_service.services.profile_dimension_client import (
    DifyProfileDimensionClient,
    ProfileDimensionResult,
    sanitize_llm_dimensions,
)
from backend.zenan_service.services.profile_rule_service import sync_rules
from backend.zenan_service.services.report_generate_client import (
    DifyReportGenerateClient,
    ReportGenerateResult,
    sanitize_narrative,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DSL_DIR = REPO_ROOT / "dify" / "zenan"


class FakeResp:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body, ensure_ascii=False)

    def json(self):
        return self._body


class FakeHttp:
    def __init__(self, resp):
        self.resp = resp
        self.calls: list[dict] = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return self.resp


def ok_body(outputs: dict) -> dict:
    return {"data": {"status": "succeeded", "outputs": outputs}}


class FakeAuditClient:
    def evaluate(self, inputs, timeout):
        return AuditModelResult(
            audit_status="approved",
            decision="approved",
            risk_level="medium",
            reason="校验通过",
            violations=[],
            missing_info=[],
            suggested_fix=None,
            confidence=0.95,
            audit_model="deepseek-v4-flash",
            latency_ms=5,
        )


class FakeExtractionService:
    def __init__(self, fields: dict | None = None):
        self.fields = fields or {
            "name": {"value": "张三", "confidence": 0.9},
            "phone": {"value": "13800000000", "confidence": 0.95},
            "intended_country": {"value": "新加坡", "confidence": 0.85},
        }

    def extract(self, text, segments=None, record=None, *, operator_id=None):
        return {
            "fields": self.fields,
            "missing_fields": [],
            "ambiguous_fields": [],
            "warnings": [],
            "needs_review": False,
            "meta": {"mode": "fake"},
        }


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=False,
        audit_model_name="deepseek-v4-flash",
        dify_base_url="http://dify.local/v1",
        dify_api_key="app-test",
        database_url=f"sqlite:///{(tmp_path / 'llm_wf_test.db').as_posix()}",
        data_dir=tmp_path / "data",
        db_fallback_to_sqlite=True,
    )
    # 旧用例在隔离 SQLite 中验证 LLM 增强通道；鉴权开关由 test_auth.py 单独覆盖。
    base.setdefault("auth_required", False)
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def env(tmp_path):
    created = []

    def _make(**overrides):
        settings = make_settings(tmp_path, **overrides)
        audit_service = AuditService(settings, FakeAuditClient(), audit_model=settings.audit_model_name)
        app = create_app(settings, audit_service=audit_service)
        app.state.lead_service = LeadService(
            settings, app.state.db, extraction_service=FakeExtractionService()
        )
        sync_rules(app.state.db)
        entry = {"app": app, "client": TestClient(app), "settings": settings}
        created.append(entry)
        return entry

    yield _make
    for entry in created:
        entry["app"].state.db.close()


def seed_user(app, *, user_id: int, real_name: str, user_type: str):
    session = app.state.db.session()
    try:
        session.add(
            SysUser(
                id=user_id,
                username=f"u{user_id}",
                real_name=real_name,
                user_type=user_type,
                department="留学一部",
                status="normal",
            )
        )
        session.commit()
    finally:
        session.close()


def seed_formal(app, *, customer_name="李雷", contact_info="13800001111") -> int:
    session = app.state.db.session()
    try:
        row = CustomerProfile(
            customer_name=customer_name,
            contact_info=contact_info,
            background_info={
                "name": customer_name,
                "phone": contact_info,
                "age": 17,
                "education": "senior_high_graduated",
                "intended_country": "新加坡",
            },
        )
        session.add(row)
        session.commit()
        return int(row.id)
    finally:
        session.close()


# ---------- 清洗函数 ----------
def test_sanitize_narrative_filters_banned_and_invalid():
    cleaned = sanitize_narrative(
        {
            "summary": "该客户符合新加坡 2+2 通道。",
            "sections": [
                {"title": "命中通道", "content": "2+2 新加坡定向培养本科班"},
                {"title": "算法", "content": "该客户适配分 88，权重最高的是留学意愿"},
                {"title": "x" * 70, "content": "ok"},
                {"title": "空", "content": ""},
            ],
        }
    )
    assert cleaned is not None
    assert cleaned["summary"] == "该客户符合新加坡 2+2 通道。"
    assert [s["title"] for s in cleaned["sections"]] == ["命中通道"]

    assert sanitize_narrative({"summary": "权重最高的维度", "sections": [{"title": "a", "content": "b"}]}) is None
    assert sanitize_narrative("not a dict") is None
    assert sanitize_narrative({"summary": "结论", "sections": []}) is None


def test_sanitize_query_parse_whitelist():
    cleaned = sanitize_query_parse(
        {
            "filters": {
                "name": "张三",
                "status": "bogus",
                "mine": True,
                "sort": "recent",
                "role": "admin",
                "permission": "all",
                "keyword": "  ",
            },
            "confidence": 1.7,
        }
    )
    assert cleaned == {
        "filters": {"name": "张三", "mine": True, "sort": "recent"},
        "confidence": 1.0,
    }
    assert sanitize_query_parse(None) is None


def test_sanitize_lead_intake_and_dimensions():
    cleaned = sanitize_lead_intake(
        {
            "fields": {"name": " 张三 ", "age": 22, "bogus": "x", "email": ""},
            "confidence": -1,
            "missing_fields": ["phone"],
            "follow_up_questions": ["请问手机号是多少？"],
        }
    )
    assert cleaned["fields"] == {"name": "张三", "age": 22}
    assert cleaned["confidence"] == 0.0
    assert cleaned["follow_up_questions"] == ["请问手机号是多少？"]
    assert sanitize_lead_intake({"fields": {}}) is None

    dims = sanitize_llm_dimensions(
        {"dimensions": {"abroad_intent": {"score": 1.4, "confidence": -0.2, "reason": "想去"}, "unknown": {"score": 1}}}
    )
    assert dims == {"abroad_intent": {"score": 1.0, "confidence": 0.0, "reason": "想去"}}
    assert sanitize_llm_dimensions({"dimensions": {}}) is None


# ---------- Dify 客户端 ----------
def test_dify_report_generate_client_ok_and_failure():
    settings = make_settings(Path("."), report_generate_api_key="app-ex06")
    http = FakeHttp(
        FakeResp(
            200,
            ok_body(
                {
                    "report_json": json.dumps(
                        {"summary": "符合新加坡 2+2 通道", "sections": [{"title": "命中通道", "content": "2+2 本科班"}]},
                        ensure_ascii=False,
                    ),
                    "model": "deepseek-v4-flash",
                }
            ),
        )
    )
    client = DifyReportGenerateClient(settings, http_client=http)
    result = client.generate(brief={"product_line": "新加坡国际本硕升学计划"}, operator_id=1)
    assert result.ok is True
    assert result.mode == "dify"
    assert result.summary == "符合新加坡 2+2 通道"
    assert result.sections == [{"title": "命中通道", "content": "2+2 本科班"}]
    call = http.calls[0]
    assert call["url"].endswith("/workflows/run")
    assert call["headers"]["Authorization"] == "Bearer app-ex06"
    assert call["json"]["response_mode"] == "blocking"

    failing = DifyReportGenerateClient(
        settings, http_client=FakeHttp(FakeResp(500, {"message": "boom"}))
    )
    bad = failing.generate(brief={})
    assert bad.ok is False
    assert bad.error == "http_500"

    not_configured = DifyReportGenerateClient(make_settings(Path("."), report_generate_api_key=""))
    missing = not_configured.generate(brief={})
    assert missing.ok is False
    assert missing.error == "not_configured"


def test_dify_lead_query_and_intake_clients():
    settings = make_settings(
        Path("."), lead_query_api_key="app-ex07", lead_intake_api_key="app-ex08"
    )
    query_http = FakeHttp(
        FakeResp(
            200,
            ok_body(
                {
                    "query_parse_json": json.dumps(
                        {"filters": {"status": "qualified", "mine": True}, "confidence": 0.8},
                        ensure_ascii=False,
                    ),
                    "model": "deepseek-v4-flash",
                }
            ),
        )
    )
    query = DifyLeadQueryClient(settings, http_client=query_http).parse(
        query="我负责的合格客户", rule_filters={}, operator_id=7
    )
    assert query.ok is True
    assert query.filters == {"status": "qualified", "mine": True}
    assert query.confidence == 0.8

    intake_http = FakeHttp(
        FakeResp(
            200,
            ok_body(
                {
                    "lead_intake_json": json.dumps(
                        {
                            "fields": {"intended_major": "计算机"},
                            "confidence": 0.7,
                            "missing_fields": ["phone"],
                            "follow_up_questions": ["方便留一下手机号吗？"],
                        },
                        ensure_ascii=False,
                    ),
                    "model": "deepseek-v4-flash",
                }
            ),
        )
    )
    intake = DifyLeadIntakeClient(settings, http_client=intake_http).parse(
        text="想读计算机", fields_hint={"name": "张三"}, operator_id=7
    )
    assert intake.ok is True
    assert intake.fields == {"intended_major": "计算机"}
    assert intake.missing_fields == ["phone"]
    assert intake.follow_up_questions == ["方便留一下手机号吗？"]

    failed = DifyLeadIntakeClient(settings, http_client=FakeHttp(FakeResp(503, {"message": "down"}))).parse(
        text="x"
    )
    assert failed.ok is False
    assert failed.error == "http_503"


def test_dify_profile_dimension_client_drops_identity_fields():
    settings = make_settings(Path("."), profile_dimension_api_key="app-ex09")
    http = FakeHttp(
        FakeResp(
            200,
            ok_body(
                {
                    "llm_dimensions_json": json.dumps(
                        {"dimensions": {"abroad_intent": {"score": 0.9, "confidence": 0.8, "reason": "明确想去"}}},
                        ensure_ascii=False,
                    ),
                    "model": "deepseek-v4-flash",
                }
            ),
        )
    )
    client = DifyProfileDimensionClient(settings, http_client=http)
    result = client.judge(
        fields={"name": "张三", "phone": "13800000000", "email": "a@b.com", "age": 18, "intended_country": "新加坡"},
        operator_id=1,
    )
    assert result.ok is True
    assert result.dimensions["abroad_intent"]["score"] == 0.9
    sent = json.loads(http.calls[0]["json"]["inputs"]["profile_json"])
    assert "name" not in sent and "phone" not in sent and "email" not in sent
    assert sent["intended_country"] == "新加坡"


# ---------- 接入：报告叙述 ----------
def test_report_uses_generate_client_and_falls_back(env):
    e = env()
    formal_id = seed_formal(e["app"])

    class OkGenerate:
        mode = "dify"

        def generate(self, *, brief, operator_id=None):
            assert "customer_name" not in brief
            return ReportGenerateResult(
                mode="dify",
                ok=True,
                summary="该客户符合新加坡 2+2 通道。",
                sections=[{"title": "命中通道", "content": "2+2 新加坡定向培养本科班"}],
                model="deepseek-v4-flash",
            )

    e["app"].state.report_service.generate_client = OkGenerate()
    resp = e["client"].post(
        "/api/zenan/reports/generate",
        json={"subject_type": "formal", "subject_id": formal_id, "product_line": "新加坡国际本硕升学计划", "polish": True, "operator_id": 1},
    )
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]["report"]
    assert report["narrative"]["summary"] == "该客户符合新加坡 2+2 通道。"
    assert report["narrative_llm"]["mode"] == "dify"
    assert report["narrative_llm"]["ok"] is True
    assert report["result"]["eligibility"] == "matched"

    class FailingGenerate:
        mode = "dify"

        def generate(self, *, brief, operator_id=None):
            return ReportGenerateResult(mode="dify", ok=False, error="timeout", error_message="模拟超时")

    e["app"].state.report_service.generate_client = FailingGenerate()
    resp = e["client"].post(
        "/api/zenan/reports/generate",
        json={"subject_type": "formal", "subject_id": formal_id, "product_line": "新加坡国际本硕升学计划", "polish": True, "operator_id": 1},
    )
    assert resp.status_code == 200, resp.text
    report = resp.json()["data"]["report"]
    assert report["narrative"]["summary"].startswith("该客户当前对「新加坡国际本硕升学计划」的研判结论")
    assert report["narrative_llm"]["mode"] == "template"
    assert report["narrative_llm"]["ok"] is False
    assert report["narrative_llm"]["error"] == "timeout"


# ---------- 接入：查询补漏 ----------
def test_search_leads_merges_llm_filters_rule_first(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="陈顾问", user_type="employee")
    session = e["app"].state.db.session()
    try:
        session.add(CrmLead(customer_name="王五", contact_info="13900002222", status="qualified", owner_employee_id=7, intended_country="德国"))
        session.commit()
    finally:
        session.close()

    class LlmQuery:
        mode = "dify"

        def parse(self, *, query, rule_filters=None, operator_id=None):
            return LeadQueryParseResult(
                mode="dify",
                ok=True,
                filters={"status": "qualified", "mine": True, "permission": "all"},
                confidence=0.9,
                model="deepseek-v4-flash",
            )

    e["app"].state.lead_service.query_client = LlmQuery()
    resp = e["client"].get(
        "/api/zenan/leads/search",
        params={"query": "德国客户", "operator_id": 7, "operator_role": "employee"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["parsed"]["llm"]["ok"] is True
    assert data["parsed"]["llm"]["mode"] == "dify"
    assert data["parsed"]["llm"]["merged"] is True
    assert data["result"]["total"] == 1
    assert data["result"]["items"][0]["customer_name"] == "王五"

    class FailingQuery:
        mode = "dify"

        def parse(self, *, query, rule_filters=None, operator_id=None):
            return LeadQueryParseResult(mode="dify", ok=False, error="timeout", error_message="模拟超时")

    e["app"].state.lead_service.query_client = FailingQuery()
    resp = e["client"].get(
        "/api/zenan/leads/search",
        params={"query": "王五", "operator_id": 7, "operator_role": "employee"},
    )
    data = resp.json()["data"]
    assert data["parsed"]["llm"]["ok"] is False
    assert data["parsed"]["llm"]["error"] == "timeout"
    assert data["result"]["total"] == 1


# ---------- 接入：录入解析 ----------
def test_intake_preview_uses_intake_client(env):
    e = env()
    seed_user(e["app"], user_id=7, real_name="陈顾问", user_type="employee")

    class OkIntake:
        mode = "dify"

        def parse(self, *, text, fields_hint=None, operator_id=None):
            return LeadIntakeResult(
                mode="dify",
                ok=True,
                fields={"intended_major": "计算机", "core_demand": "想进新加坡 2+2"},
                confidence=0.75,
                missing_fields=["phone"],
                follow_up_questions=["方便留一下手机号吗？"],
                model="deepseek-v4-flash",
            )

    e["app"].state.lead_service.intake_client = OkIntake()
    resp = e["client"].post(
        "/api/zenan/leads/intake/preview",
        json={"text": "我叫张三，想去新加坡读计算机", "operator_id": 7, "operator_role": "employee"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["intake_llm"]["mode"] == "dify"
    assert data["intake_llm"]["ok"] is True
    assert data["intake_confidence"] == 0.75
    assert data["follow_up_questions"] == ["方便留一下手机号吗？"]
    assert data["preview"]["intended_major"] == "计算机"
    assert data["write_op"]["params"]["intended_major"] == "计算机"
    # 预览仍只读
    session = e["app"].state.db.session()
    try:
        assert session.query(CrmLead).count() == 0
    finally:
        session.close()

    class FailingIntake:
        mode = "dify"

        def parse(self, *, text, fields_hint=None, operator_id=None):
            return LeadIntakeResult(mode="dify", ok=False, error="timeout", error_message="模拟超时")

    e["app"].state.lead_service.intake_client = FailingIntake()
    resp = e["client"].post(
        "/api/zenan/leads/intake/preview",
        json={"text": "我叫张三，想去新加坡读计算机", "operator_id": 7, "operator_role": "employee"},
    )
    data = resp.json()["data"]
    assert data["intake_llm"]["mode"] == "template"
    assert data["intake_llm"]["ok"] is False
    assert data["preview"]["customer_name"] == "张三"


# ---------- 接入：维度判断接口 ----------
def test_dimensions_judge_endpoint(env):
    e = env()

    class OkJudge:
        mode = "dify"

        def judge(self, *, fields, evidence=None, operator_id=None):
            return ProfileDimensionResult(
                mode="dify",
                ok=True,
                dimensions={"abroad_intent": {"score": 0.9, "confidence": 0.8, "reason": "明确想去"}},
                model="deepseek-v4-flash",
                latency_ms=12,
            )

    e["app"].state.profile_dimension_client = OkJudge()
    resp = e["client"].post(
        "/api/zenan/profile/dimensions/judge",
        json={"fields": {"age": 18, "intended_country": "新加坡"}, "operator_id": 1},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["mode"] == "dify"
    assert data["ok"] is True
    assert data["llm_dimensions"]["abroad_intent"]["score"] == 0.9
    assert any(dim["key"] == "abroad_intent" for dim in data["dimensions"])

    class FailJudge:
        mode = "dify"

        def judge(self, *, fields, evidence=None, operator_id=None):
            return ProfileDimensionResult(mode="dify", ok=False, error="timeout", error_message="模拟超时")

    e["app"].state.profile_dimension_client = FailJudge()
    resp = e["client"].post(
        "/api/zenan/profile/dimensions/judge",
        json={"fields": {"age": 18}, "operator_id": 1},
    )
    data = resp.json()["data"]
    assert data["mode"] == "template"
    assert data["ok"] is False
    assert data["llm_dimensions"] == {}
    assert data["dimensions"]


# ---------- DSL 结构 ----------
@pytest.mark.parametrize(
    "filename,app_name,expected_outputs",
    [
        ("EX-06_report_generate.yml", "EX-06_report_generate", {"report_json", "model"}),
        ("EX-07_lead_query_parse.yml", "EX-07_lead_query_parse", {"query_parse_json", "model"}),
        ("EX-08_lead_intake.yml", "EX-08_lead_intake", {"lead_intake_json", "model"}),
        ("EX-09_profile_dimension_judge.yml", "EX-09_profile_dimension_judge", {"llm_dimensions_json", "model"}),
    ],
)
def test_ex06_to_ex09_dsl_structure(filename, app_name, expected_outputs):
    dsl = yaml.safe_load((DSL_DIR / filename).read_text(encoding="utf-8"))
    assert dsl["kind"] == "app"
    assert dsl["app"]["mode"] == "workflow"
    assert dsl["app"]["name"] == app_name
    nodes = [node["data"] for node in dsl["workflow"]["graph"]["nodes"]]
    assert [data["type"] for data in nodes] == ["start", "code", "llm", "code", "end"]
    llm = next(data for data in nodes if data["type"] == "llm")
    assert llm["model"]["name"] == "deepseek-v4-flash"
    end = next(data for data in nodes if data["type"] == "end")
    end_vars = {item["variable"] for item in end["outputs"]}
    assert end_vars == expected_outputs
    # 两个 code 节点可执行
    for data in nodes:
        if data["type"] == "code":
            namespace: dict = {}
            exec(data["code"], namespace)
            assert callable(namespace.get("main"))


def test_dsl_normalize_code_handles_messy_llm_text():
    dsl = yaml.safe_load((DSL_DIR / "EX-06_report_generate.yml").read_text(encoding="utf-8"))
    nodes = {node["data"].get("title", ""): node["data"] for node in dsl["workflow"]["graph"]["nodes"]}
    normalize = next(data for data in nodes.values() if data.get("type") == "code" and "结果规范化" in data.get("title", ""))
    namespace: dict = {}
    exec(normalize["code"], namespace)
    out = namespace["main"](
        "```json\n" + json.dumps({"summary": "结论", "sections": [{"title": "依据", "content": "符合条件"}]}, ensure_ascii=False) + "\n```"
    )
    parsed = json.loads(out["report_json"])
    assert parsed["summary"] == "结论"
    assert parsed["sections"][0]["title"] == "依据"
    assert out["model"] == "deepseek-v4-flash"

    bad = namespace["main"]("不是 JSON")
    assert json.loads(bad["report_json"]) == {}
