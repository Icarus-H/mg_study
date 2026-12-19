"""M1-10 批量任务与失败处理测试：异步/同步执行、进度、单条失败隔离、重试、失败清单下载。"""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.zenan_service.config import Settings
from backend.zenan_service.main import create_app
from backend.zenan_service.models import CustomerProfile
from backend.zenan_service.services.profile_rule_service import sync_rules

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        mock_base_services=True,
        database_url=f"sqlite:///{(tmp_path / 'batch_test.db').as_posix()}",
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


def seed_formal(app, *, fields=None, customer_name="批量测试") -> int:
    session = app.state.db.session()
    try:
        row = CustomerProfile(
            customer_name=customer_name,
            contact_info="13900000003",
            background_info={"fields": fields or {}},
            is_reviewed=0,
        )
        session.add(row)
        session.commit()
        return int(row.id)
    finally:
        session.close()


def test_extract_job_partial_success_and_failure_isolation(env):
    entry = env()
    client = entry["client"]
    resp = client.post(
        "/api/zenan/batch/jobs",
        json={
            "job_type": "extract_source",
            "items": [
                {"text": "姓名：张三\n手机号：13800000001\n意向国家：新加坡"},
                {"text": ""},
                {"record": {"姓名": "李四", "手机号": "13900000002"}},
            ],
            "run_async": False,
            "created_by": 2,
            "created_role": "manager",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["job_type"] == "extract_source"
    assert data["status"] == "partial_success"
    assert data["total"] == 3
    assert data["processed"] == 3
    assert data["succeeded"] == 2
    assert data["failed"] == 1
    assert data["pending"] == 0
    assert data["progress_percent"] == 100.0
    items = data["items"]
    assert [item["status"] for item in items] == ["success", "failed", "success"]
    assert items[0]["result"]["source_id"]
    assert items[0]["result"]["extraction_saved"] is True
    assert "ValidationFailed" in items[1]["error_message"]
    assert items[1]["attempts"] == 1
    assert items[2]["result"]["source_id"]

    job_id = data["job_id"]
    got = client.get(f"/api/zenan/batch/jobs/{job_id}")
    assert got.status_code == 200
    assert got.json()["data"]["status"] == "partial_success"

    listed = client.get("/api/zenan/batch/jobs", params={"job_type": "extract_source"})
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] >= 1


def test_excel_upload_creates_job_per_row(env):
    entry = env()
    client = entry["client"]
    csv_content = "姓名,手机号,意向国家\n张三,13800000001,新加坡\n李四,13900000002,德国\n"
    resp = client.post(
        "/api/zenan/batch/jobs/excel",
        files={"file": ("students.csv", csv_content.encode("utf-8-sig"), "text/csv")},
        data={"run_async": "false"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["job_type"] == "extract_source"
    assert data["status"] == "completed"
    assert data["total"] == 2
    assert data["succeeded"] == 2
    assert data["failed"] == 0
    assert all(item["status"] == "success" for item in data["items"])
    assert data["params"]["source"] == "excel"


def test_files_upload_with_one_bad_pdf_is_isolated(env):
    entry = env()
    client = entry["client"]
    resp = client.post(
        "/api/zenan/batch/jobs/files",
        files=[
            ("files", ("a.txt", "姓名：王五\n手机号：13700000001".encode("utf-8"), "text/plain")),
            ("files", ("broken.pdf", b"not a real pdf", "application/pdf")),
        ],
        data={"run_async": "false"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["job_type"] == "extract_source"
    assert data["status"] == "partial_success"
    assert data["total"] == 2
    assert data["succeeded"] == 1
    assert data["failed"] == 1
    assert data["items"][0]["status"] == "success"
    assert data["items"][1]["status"] == "failed"


def test_evaluate_and_report_jobs(env):
    entry = env()
    app, client = entry["app"], entry["client"]
    formal_id = seed_formal(app)
    resp = client.post(
        "/api/zenan/batch/jobs",
        json={
            "job_type": "evaluate_subject",
            "items": [
                {"subject_type": "formal", "subject_id": formal_id},
                {"subject_type": "formal", "subject_id": 999999},
            ],
            "run_async": False,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "partial_success"
    assert data["succeeded"] == 1
    assert data["failed"] == 1
    ok_item = data["items"][0]
    assert ok_item["status"] == "success"
    assert ok_item["result"]["subject_id"] == formal_id
    assert ok_item["result"]["product_count"] >= 1
    assert data["items"][1]["status"] == "failed"

    resp = client.post(
        "/api/zenan/batch/jobs",
        json={
            "job_type": "generate_report",
            "items": [{"subject_type": "formal", "subject_id": formal_id, "polish": False}],
            "run_async": False,
        },
    )
    assert resp.status_code == 200, resp.text
    report_job = resp.json()["data"]
    assert report_job["status"] == "completed"
    result = report_job["items"][0]["result"]
    assert result["report_id"] >= 1
    assert result["subject_id"] == formal_id


def test_retry_only_failed_items_increments_attempts(env):
    entry = env()
    client = entry["client"]
    resp = client.post(
        "/api/zenan/batch/jobs",
        json={
            "job_type": "extract_source",
            "items": [{"text": "姓名：赵六"}, {"text": ""}],
            "run_async": False,
        },
    )
    data = resp.json()["data"]
    assert data["status"] == "partial_success"
    job_id = data["job_id"]
    failed_item = [item for item in data["items"] if item["status"] == "failed"][0]
    good_item = [item for item in data["items"] if item["status"] == "success"][0]

    resp = client.post(
        f"/api/zenan/batch/jobs/{job_id}/retry",
        json={"item_ids": [failed_item["item_id"]], "run_async": False},
    )
    assert resp.status_code == 200, resp.text
    retried = resp.json()["data"]
    assert retried["status"] == "partial_success"
    assert retried["failed"] == 1
    after_failed = [i for i in retried["items"] if i["item_id"] == failed_item["item_id"]][0]
    after_good = [i for i in retried["items"] if i["item_id"] == good_item["item_id"]][0]
    assert after_failed["attempts"] == 2
    assert after_failed["status"] == "failed"
    assert after_good["attempts"] == 1
    assert after_good["status"] == "success"


def test_failed_items_and_export_excel(env):
    entry = env()
    client = entry["client"]
    resp = client.post(
        "/api/zenan/batch/jobs",
        json={
            "job_type": "evaluate_subject",
            "items": [{"subject_type": "formal", "subject_id": 888888}],
            "run_async": False,
        },
    )
    job_id = resp.json()["data"]["job_id"]
    failed = client.get(f"/api/zenan/batch/jobs/{job_id}/failed-items")
    assert failed.status_code == 200
    failed_data = failed.json()["data"]
    assert failed_data["total"] == 1
    assert failed_data["items"][0]["input_summary"].startswith("formal #888888")

    export = client.get(f"/api/zenan/batch/jobs/{job_id}/failures/export")
    assert export.status_code == 200
    assert export.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert export.headers["X-Batch-Failed-Count"] == "1"
    wb = load_workbook(io.BytesIO(export.content))
    ws = wb.active
    assert ws.cell(row=1, column=1).value == "序号"
    assert ws.cell(row=2, column=1).value == 1


def test_cancel_pending_job(env):
    entry = env()
    app, client = entry["app"], entry["client"]
    # 阻止后台线程真正执行，模拟排队中的任务
    app.state.batch_service._start_async = lambda job_id: None
    resp = client.post(
        "/api/zenan/batch/jobs",
        json={
            "job_type": "extract_source",
            "items": [{"text": "姓名：钱七"}],
            "run_async": True,
        },
    )
    data = resp.json()["data"]
    assert data["status"] == "pending"
    job_id = data["job_id"]

    cancelled = client.post(f"/api/zenan/batch/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["data"]["status"] == "cancelled"

    again = client.post(f"/api/zenan/batch/jobs/{job_id}/cancel")
    assert again.status_code == 400
    assert again.json()["code"] == 4001


def test_input_summary_is_masked():
    from backend.zenan_service.services.batch_service import BatchService

    summary = BatchService._input_summary({"text": "手机号 13812345678 联系我"})
    assert "13812345678" not in summary
    assert "*" in summary
