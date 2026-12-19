"""M1-06 结果输出与系统回写测试：研判报告、批量 Excel 导出、推荐理由润色、CRM 回写。"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import (
    CrmLead,
    CustomerProfile,
    CustomerReport,
    SysUser,
)
from backend.zenan_service.services.profile_rule_service import sync_rules
from backend.zenan_service.services.report_polish_client import (
    DifyReportPolishClient,
    ReportPolishResult,
    sanitize_reasons,
)
from backend.zenan_service.services.report_service import EXPORT_COLUMNS

REPO_ROOT = Path(__file__).resolve().parents[3]
DSL_PATH = REPO_ROOT / "dify" / "zenan" / "EX-05_report_polish.yml"
PROMPT_PATH = (
    REPO_ROOT / "backend" / "zenan_service" / "prompts" / "report_polish_system_v1.md"
)


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'reports_test.db').as_posix()}",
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


def seed_formal(app, *, customer_name="李雷", contact_info="13800001111", background=None) -> int:
    session = app.state.db.session()
    try:
        row = CustomerProfile(
            customer_name=customer_name,
            contact_info=contact_info,
            background_info=background
            if background is not None
            else {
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


def seed_employee(app, *, user_id: int, real_name: str = "陈顾问", status: str = "normal") -> int:
    session = app.state.db.session()
    try:
        session.add(
            SysUser(
                id=user_id,
                username=f"emp{user_id}",
                real_name=real_name,
                user_type="employee",
                status=status,
            )
        )
        session.commit()
        return user_id
    finally:
        session.close()


def preview_body(action_id: str, params: dict, **overrides) -> dict:
    body = {
        "action_id": action_id,
        "params": params,
        "conversation_id": "conv-1",
        "turn_id": "turn-1",
        "operator_id": 1,
        "operator_role": "manager",
        "reason": "客户研判合格，回写线索并分配跟进人",
        "user_message": "把这个合格客户回写 CRM 线索，分配给陈顾问",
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
        "operator_id": 1,
        "operator_role": "manager",
        "user_confirmation": "确认",
    }
    body.update(overrides)
    return body


def generate_report(client, subject_id: int, **overrides) -> dict:
    body = {
        "subject_type": "formal",
        "subject_id": subject_id,
        "product_line": "新加坡国际本硕升学计划",
        "polish": True,
        "record_snapshot": False,
        "operator_id": 1,
    }
    body.update(overrides)
    resp = client.post("/api/zenan/reports/generate", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["report_id"] > 0
    return data


# ---------- 单客户研判报告 ----------
def test_generate_report_matches_and_hides_internal_dimensions(env):
    e = env()
    formal_id = seed_formal(e["app"])

    data = generate_report(e["client"], formal_id)
    report = data["report"]
    assert report["subject"]["subject_id"] == formal_id
    assert report["subject"]["customer_name"] == "李雷"
    assert report["product_line"] == "新加坡国际本硕升学计划"
    result = report["result"]
    assert result["eligibility"] == "matched"
    assert result["rule"]["rule_name"]
    assert result["matched_tracks"]
    assert result["reasons"]
    assert result["next_questions"]
    # 面向用户的报告不暴露内部维度/权重/置信度等算法口径
    text = json.dumps(report, ensure_ascii=False)
    for token in ("dimensions", "score_model", "fit_confidence", "coverage"):
        assert token not in text
    assert data["llm_mode"] == "mock"

    # 已落库，可通过列表与详情读取
    listed = e["client"].get("/api/zenan/reports", params={"subject_id": formal_id})
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 1
    detail = e["client"].get(f"/api/zenan/reports/{data['report_id']}")
    assert detail.status_code == 200
    assert detail.json()["data"]["report_id"] == data["report_id"]

    missing = e["client"].get("/api/zenan/reports/99999")
    assert missing.status_code == 404
    assert missing.json()["code"] == 4040


def test_generate_report_validates_subject_and_product(env):
    e = env()
    resp = e["client"].post(
        "/api/zenan/reports/generate",
        json={"subject_type": "formal", "subject_id": 9999},
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == 4040

    formal_id = seed_formal(e["app"])
    resp = e["client"].post(
        "/api/zenan/reports/generate",
        json={"subject_type": "formal", "subject_id": formal_id, "product_line": "不存在的产品"},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001


def test_generate_report_polish_failure_falls_back_to_template(env):
    class FailingPolish:
        mode = "dify"

        def polish(self, **kwargs):
            return ReportPolishResult(
                mode="dify", error="timeout", error_message="模拟超时", ok=False
            )

    e = env()
    formal_id = seed_formal(e["app"])
    e["app"].state.report_service.polish_client = FailingPolish()
    data = generate_report(e["client"], formal_id)
    report = data["report"]
    assert data["llm_mode"] == "template"
    assert report["llm"]["ok"] is False
    assert report["llm"]["error"] == "timeout"
    assert report["result"]["reasons"] == report["result"]["base_reasons"]


# ---------- 批量 Excel 导出 ----------
def test_export_excel_has_fixed_columns_and_rows(env):
    e = env()
    formal_id = seed_formal(e["app"])
    resp = e["client"].post(
        "/api/zenan/reports/export",
        json={"subject_type": "formal", "subject_ids": [formal_id], "polish": False},
    )
    assert resp.status_code == 200, resp.text
    assert "spreadsheetml" in resp.headers["content-type"]
    # 未指定产品线时每个产品线一行：新加坡（符合）+ 中德（不符合）
    assert resp.headers["X-Report-Row-Count"] == "2"
    workbook = load_workbook(io.BytesIO(resp.content))
    sheet = workbook["客户研判结果"]
    header = [cell.value for cell in sheet[1]]
    assert header == [label for label, _key in EXPORT_COLUMNS]
    assert len(header) == 16
    assert sheet.max_row == 3
    records = [dict(zip(header, [cell.value for cell in row])) for row in sheet.iter_rows(min_row=2)]
    record = next(r for r in records if r["产品线"] == "新加坡国际本硕升学计划")
    assert record["客户姓名"] == "李雷"
    assert record["匹配结论"] == "符合"
    assert record["推荐理由"]
    # 本用例直接建正式画像、没有证据账本记录，原文依据列为空（列本身存在）
    assert "原文依据" in record

    missing = e["client"].post(
        "/api/zenan/reports/export",
        json={"subject_type": "formal", "subject_ids": [9999]},
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == 4040


# ---------- 推荐理由润色 ----------
def test_sanitize_reasons_drops_internal_tokens_and_long_text():
    reasons = sanitize_reasons(
        [
            "符合 2+2 通道的年龄与学历条件，可直接申请定向培养本科班",
            "该客户适配分 88，权重最高的维度是留学意愿",
            "",
            "x" * 400,
            "符合 2+2 通道的年龄与学历条件，可直接申请定向培养本科班",
        ]
    )
    assert reasons == ["符合 2+2 通道的年龄与学历条件，可直接申请定向培养本科班"]


def test_dify_polish_client_parses_reasons_and_handles_errors():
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
            self.calls = []

        def post(self, url, json=None, headers=None, timeout=None):
            self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
            return self.resp

    settings = Settings(
        mock_base_services=False,
        dify_base_url="http://dify.local/v1",
        report_polish_api_key="app-test",
    )
    ok_http = FakeHttp(
        FakeResp(
            200,
            {
                "data": {
                    "status": "succeeded",
                    "outputs": {
                        "reasons": json.dumps(
                            {"reasons": ["符合 2+2 通道的年龄与学历条件，可申请定向培养本科班"]},
                            ensure_ascii=False,
                        ),
                        "model": "deepseek-v4-flash",
                    },
                }
            },
        )
    )
    client = DifyReportPolishClient(settings, http_client=ok_http)
    result = client.polish(
        product_line="新加坡国际本硕升学计划",
        eligibility="matched",
        eligibility_label="合格",
        match_label="高适配",
        match_score=85,
        base_reasons=["符合 2+2 通道的硬性条件"],
        matched_tracks=[{"track_name": "2+2 新加坡定向培养本科班", "sub_projects": [], "reasons": []}],
        next_questions=[],
        operator_id=1,
    )
    assert result.ok is True
    assert result.reasons == ["符合 2+2 通道的年龄与学历条件，可申请定向培养本科班"]
    call = ok_http.calls[0]
    assert call["url"].endswith("/workflows/run")
    assert call["json"]["response_mode"] == "blocking"
    assert call["headers"]["Authorization"] == "Bearer app-test"
    brief = json.loads(call["json"]["inputs"]["brief"])
    assert "customer_name" not in brief
    assert brief["product_line"] == "新加坡国际本硕升学计划"

    fail_client = DifyReportPolishClient(
        settings, http_client=FakeHttp(FakeResp(500, {"message": "boom"}))
    )
    failed = fail_client.polish(
        product_line="新加坡国际本硕升学计划",
        eligibility="matched",
        eligibility_label="合格",
        match_label="高适配",
        match_score=85,
        base_reasons=[],
        matched_tracks=[],
        next_questions=[],
    )
    assert failed.ok is False
    assert failed.error == "http_500"


def test_ex05_dsl_structure_and_prompt_archive():
    dsl = yaml.safe_load(DSL_PATH.read_text(encoding="utf-8"))
    assert dsl["kind"] == "app"
    assert dsl["app"]["mode"] == "workflow"
    assert dsl["app"]["name"] == "EX-05_report_polish"
    nodes = {node["id"]: node["data"] for node in dsl["workflow"]["graph"]["nodes"]}
    types = [data["type"] for data in nodes.values()]
    assert types == ["start", "code", "llm", "code", "end"]
    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    system_text = next(
        data["prompt_template"][0]["text"]
        for data in nodes.values()
        if data.get("type") == "llm"
    )
    assert system_text.strip() == prompt.strip()

    # 结果规范化 Code 节点会过滤内部算法口径词
    normalize = next(data for data in nodes.values() if data.get("type") == "code" and "结果规范化" in data.get("title", ""))
    namespace: dict = {}
    exec(normalize["code"], namespace)
    out = namespace["main"](
        json.dumps(
            {
                "reasons": [
                    "符合 2+2 通道的年龄与学历条件，可申请定向培养本科班",
                    "适配分 88，权重最高的维度是留学意愿",
                ]
            },
            ensure_ascii=False,
        )
    )
    parsed = json.loads(out["reasons"])
    assert parsed["reasons"] == ["符合 2+2 通道的年龄与学历条件，可申请定向培养本科班"]
    assert out["model"] == "deepseek-v4-flash"


# ---------- 合格客户回写 CRM 线索并分配跟进人 ----------
def test_writeback_creates_lead_through_write_ops(env):
    e = env()
    formal_id = seed_formal(e["app"])
    report = generate_report(e["client"], formal_id)
    owner_id = seed_employee(e["app"], user_id=20, real_name="陈顾问")

    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": report["report_id"], "owner_employee_id": owner_id},
        ),
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()["data"]
    assert preview["status"] == "pending_confirm"
    assert preview["action_type"] == "db_write"
    assert preview["risk_level"] == "medium"
    assert preview["target_label"].startswith("新线索「李雷」")
    assert any(change["field"] == "owner_employee_id" and change["after"] == owner_id for change in preview["changes"])
    # 预览阶段不落库
    session = e["app"].state.db.session()
    try:
        assert session.query(CrmLead).count() == 0
    finally:
        session.close()

    resp = e["client"].post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(preview["request_id"], preview["confirm_token"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "executed"
    assert data["result"]["created"] is True
    lead_id = data["result"]["lead_id"]
    session = e["app"].state.db.session()
    try:
        lead = session.get(CrmLead, lead_id)
        assert lead is not None
        assert lead.customer_name == "李雷"
        assert lead.contact_info == "13800001111"
        assert lead.customer_profile_id == formal_id
        assert lead.owner_employee_id == owner_id
        assert lead.status == "new"
        assert lead.source_channel == "新加坡国际本硕升学计划"
        assert lead.age == 17
        assert lead.education_level
    finally:
        session.close()


def test_writeback_existing_lead_only_updates_owner(env):
    e = env()
    formal_id = seed_formal(e["app"])
    report = generate_report(e["client"], formal_id)
    seed_employee(e["app"], user_id=21, real_name="沈顾问")
    seed_employee(e["app"], user_id=22, real_name="韩顾问")

    session = e["app"].state.db.session()
    try:
        lead = CrmLead(
            customer_name="李雷",
            contact_info="13800001111",
            customer_profile_id=formal_id,
            status="contacting",
            owner_employee_id=21,
            is_merged=0,
        )
        session.add(lead)
        session.commit()
        lead_id = int(lead.id)
    finally:
        session.close()

    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": report["report_id"], "owner_employee_id": 22},
        ),
    )
    assert resp.status_code == 200, resp.text
    preview = resp.json()["data"]
    assert preview["target_id"] == str(lead_id)
    assert preview["before"] == {"owner_employee_id": 21}
    assert preview["after"] == {"owner_employee_id": 22}
    assert preview["summary"].startswith("将客户「李雷」")

    resp = e["client"].post(
        "/api/zenan/write-ops/confirm",
        json=confirm_body(preview["request_id"], preview["confirm_token"]),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["result"]["created"] is False
    session = e["app"].state.db.session()
    try:
        lead = session.get(CrmLead, lead_id)
        assert lead.owner_employee_id == 22
        assert lead.status == "contacting"
        assert session.query(CrmLead).count() == 1
    finally:
        session.close()

    # 再次分配给同一跟进人 → 拒绝
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": report["report_id"], "owner_employee_id": 22},
        ),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001


def test_writeback_rejects_non_matched_report_and_bad_owner(env):
    e = env()
    # 20 岁初中学历：sg_2plus2 学历对但年龄超限，其余通道学历不符 → not_matched
    formal_id = seed_formal(
        e["app"],
        background={"name": "王五", "phone": "13900002222", "age": 20, "education": "junior_high_graduated"},
    )
    report = generate_report(e["client"], formal_id)
    assert report["report"]["result"]["eligibility"] != "matched"
    seed_employee(e["app"], user_id=30, real_name="曹顾问")

    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": report["report_id"], "owner_employee_id": 30},
        ),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001
    assert "不是合格" in resp.json()["message"]

    matched = generate_report(e["client"], seed_formal(e["app"]))
    # 跟进人不存在
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": matched["report_id"], "owner_employee_id": 999},
        ),
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == 4040

    # 跟进人不是员工账号（student）
    session = e["app"].state.db.session()
    try:
        session.add(
            SysUser(id=31, username="stu31", real_name="学生", user_type="student", status="normal")
        )
        session.commit()
    finally:
        session.close()
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": matched["report_id"], "owner_employee_id": 31},
        ),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 4001


def test_writeback_permission_employee_only_self(env):
    e = env()
    formal_id = seed_formal(e["app"])
    report = generate_report(e["client"], formal_id)
    seed_employee(e["app"], user_id=40, real_name="范顾问")
    seed_employee(e["app"], user_id=41, real_name="高顾问")

    # employee 不能分配给他人
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": report["report_id"], "owner_employee_id": 41},
            operator_id=40,
            operator_role="employee",
        ),
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 4030

    # employee 可以分配给自己
    resp = e["client"].post(
        "/api/zenan/write-ops/preview",
        json=preview_body(
            "crm.lead.upsert_from_report",
            {"report_id": report["report_id"], "owner_employee_id": 40},
            operator_id=40,
            operator_role="employee",
        ),
    )
    assert resp.status_code == 200, resp.text

    # team_leader / student 不能写 crm_lead
    for role in ("team_leader", "student"):
        resp = e["client"].post(
            "/api/zenan/write-ops/preview",
            json=preview_body(
                "crm.lead.upsert_from_report",
                {"report_id": report["report_id"], "owner_employee_id": 40},
                operator_id=1,
                operator_role=role,
            ),
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 4030


def test_write_ops_catalog_lists_writeback_action(env):
    e = env()
    resp = e["client"].get("/api/zenan/write-ops/catalog")
    assert resp.status_code == 200
    ids = [item["action_id"] for item in resp.json()["data"]["actions"]]
    assert "crm.lead.upsert_from_report" in ids
