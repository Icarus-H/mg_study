"""Unit tests for M5-06 report workflow, exports, notifications and scheduler (no live DB)."""

from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from openpyxl import load_workbook  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from config import Settings  # noqa: E402
from schemas.report import (  # noqa: E402
    ReportPreviewRequest,
    RerunReportRequest,
    ScheduleCreateRequest,
    ScheduleUpdateRequest,
    TemplateConfig,
)
from services import notification_client as nc  # noqa: E402
from services import report_export as exp  # noqa: E402
from services import report_scheduler as sched  # noqa: E402
from services import report_workflow as wf  # noqa: E402
from services.report_permissions import (  # noqa: E402
    Actor,
    actor_from_row,
    can_access_report,
    can_generate_report,
    can_modify_schedule,
    can_view_schedule,
    normalize_scope,
)
from services.report_service import METRIC_META, ReportServiceError  # noqa: E402

DAY = date(2026, 11, 2)


def make_settings(**overrides) -> Settings:
    base = dict(
        mysql_host="127.0.0.1",
        mysql_port=3306,
        mysql_database="education_service",
        mysql_user="root",
        mysql_password="",
    )
    base.update(overrides)
    return Settings(**base)


def make_actor(uid: int, user_type: str, role_code: str, department: str, status: str = "normal") -> Actor:
    return Actor(
        id=uid,
        real_name=f"user-{uid}",
        user_type=user_type,
        role_code=role_code,
        role_status=1,
        department=department,
        status=status,
    )


ADMIN = make_actor(1, "admin", "admin", "总经办")
MANAGER = make_actor(2, "employee", "manager", "国际留学与市场销售部")
MANAGER_FENG = make_actor(8, "employee", "manager", "智能报告与数据组")
TEACH_TEAM = make_actor(3, "employee", "team_leader", "教务与学生服务部")
PSYCH_TEAM = make_actor(12, "employee", "team_leader", "学生心理关怀中心")
EMPLOYEE = make_actor(4, "employee", "employee", "双元制与新加坡项目组")
STUDENT = make_actor(5, "student", "student", "数字媒体技术1班")


class FakeCursor:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.executions: list[tuple[str, object]] = []
        self.lastrowid = 0
        self.last_params = None
        self._rows: list[dict] = []

    def execute(self, sql, params=None):
        # Production SQL constants are formatted across lines; normalise the
        # leading whitespace so handlers can match on the statement prefix.
        sql = sql.strip()
        self.executions.append((sql, params))
        self.last_params = params
        result = self.handler(sql, params, self)
        if result is None:
            result = []
        if isinstance(result, dict):
            result = [result]
        self._rows = list(result)
        return len(self._rows)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


def cursor_provider(cursor):
    @contextmanager
    def _cm(_settings):
        yield cursor

    return _cm


def sample_metrics():
    values = {
        "due_count": 11,
        "submitted_count": 5,
        "unsubmitted_count": 6,
        "supplement_count": 5,
        "submission_rate": 45.45,
        "risk_count": 2,
        "unsubmitted_list": [
            {
                "user_id": 3,
                "real_name": "林班主任",
                "department": "教务与学生服务部",
                "org_name": "教务与学生服务部",
            }
        ],
    }
    result = []
    for key, value in values.items():
        meta = METRIC_META[key]
        result.append(
            {
                "metric_key": key,
                "value": value,
                "unit": meta["unit"],
                "formula": meta["formula"],
                "source_table": meta["source_table"],
                "time_range": {"start": "2026-11-02", "end": "2026-11-02"},
                "drilldown_query": f"/api/junjie/report/drilldown?metric_key={key}&report_date=2026-11-02",
            }
        )
    return result


def sample_validation():
    return {
        "status": "warning",
        "row_count": 4,
        "threshold_percent": 300.0,
        "errors": [],
        "warnings": [{"code": "NO_BASELINE_DATA", "message": "上一自然日无日报记录"}],
        "alerts": [
            {
                "metric_key": "due_count",
                "message": "due_count 异常上涨",
                "change_percent": 350.0,
                "threshold_percent": 300.0,
            }
        ],
    }


def build_sample_payload(template_config=None):
    result = {
        "report_date": "2026-11-02",
        "previous_date": "2026-11-01",
        "metrics": sample_metrics(),
        "validation": sample_validation(),
    }
    with patch.object(wf, "_build_daily_result", return_value=result):
        return wf._build_daily_payload(
            object(),
            DAY,
            make_settings(),
            template_config=template_config,
            scope=None,
            generated_by=1,
            generated_by_name="系统管理员",
        )


def full_report_row(**overrides):
    row = {
        "id": 31,
        "report_type": "daily_summary",
        "report_title": "员工日报汇总（2026-11-02）",
        "report_content": json.dumps(build_sample_payload()["content"], ensure_ascii=False),
        "report_html": "<html>report</html>",
        "period_start": DAY,
        "period_end": DAY,
        "generated_by": 1,
        "status": "completed",
        "error_message": None,
        "sql_stats": json.dumps(build_sample_payload()["snapshot"], ensure_ascii=False),
        "version_no": 1,
        "is_formal": 1,
        "is_current": 1,
        "source_report_id": None,
        "trigger_source": "manual_preview",
        "schedule_id": None,
        "template_config": None,
        "department_scope": None,
        "confirmed_by": 1,
        "confirmed_at": datetime(2026, 12, 18, 21, 0, 0),
        "notification_status": None,
        "notification_error": None,
        "create_time": datetime(2026, 12, 18, 21, 0, 0),
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# permissions
# ---------------------------------------------------------------------------


class PermissionTests(unittest.TestCase):
    def test_actor_from_row_and_admin_all_access(self):
        actor = actor_from_row(
            {
                "id": 1,
                "real_name": "系统管理员",
                "user_type": "admin",
                "role_id": 1,
                "role_code": "admin",
                "role_status": 1,
                "department": "总经办",
                "status": "normal",
            }
        )
        self.assertTrue(actor.is_admin)
        self.assertTrue(actor.is_manager is False)
        self.assertTrue(can_generate_report(actor, "psych_weekly", None))
        self.assertTrue(can_access_report(actor, {"report_type": "psych_weekly", "department_scope": "其他部门"}, "export"))
        self.assertTrue(can_view_schedule(actor, {"report_type": "psych_weekly"}))
        self.assertTrue(can_modify_schedule(actor, {"report_type": "psych_weekly"}))

    def test_manager_allowed_types_company_or_own_department_only(self):
        report_allowed = {"report_type": "daily_summary", "department_scope": None}
        report_own = {"report_type": "weekly_summary", "department_scope": MANAGER.department}
        report_other = {"report_type": "complaint_weekly", "department_scope": "教务与学生服务部"}
        report_psych = {"report_type": "psych_weekly", "department_scope": None}
        for action in ("view", "export", "generate", "confirm"):
            self.assertTrue(can_access_report(MANAGER, report_allowed, action))
            self.assertTrue(can_access_report(MANAGER, report_own, action))
            self.assertFalse(can_access_report(MANAGER, report_other, action))
            self.assertFalse(can_access_report(MANAGER, report_psych, action))
        self.assertFalse(can_access_report(MANAGER, report_allowed, "delete"))
        self.assertTrue(can_generate_report(MANAGER, "customer_ops", None))
        self.assertTrue(can_generate_report(MANAGER, "daily_summary", MANAGER.department))
        self.assertFalse(can_generate_report(MANAGER, "daily_summary", "其他部门"))
        self.assertFalse(can_generate_report(MANAGER, "psych_weekly", None))
        self.assertTrue(can_view_schedule(MANAGER, {"report_type": "daily_summary", "department_scope": None}))
        self.assertTrue(can_modify_schedule(MANAGER, {"report_type": "daily_summary", "department_scope": MANAGER.department}))
        self.assertFalse(can_modify_schedule(MANAGER, {"report_type": "psych_weekly", "department_scope": None}))
        self.assertFalse(can_modify_schedule(MANAGER, {"report_type": "daily_summary", "department_scope": "教务与学生服务部"}))

    def test_team_leader_readonly_own_department_formal_current_only(self):
        own_ok = {
            "report_type": "daily_summary",
            "department_scope": "教务与学生服务部",
            "is_formal": 1,
            "is_current": 1,
        }
        self.assertTrue(can_access_report(TEACH_TEAM, own_ok, "view"))
        self.assertFalse(can_access_report(TEACH_TEAM, own_ok, "export"))
        self.assertFalse(can_access_report(TEACH_TEAM, own_ok, "confirm"))
        self.assertFalse(can_access_report(TEACH_TEAM, {**own_ok, "is_formal": 0}, "view"))
        self.assertFalse(can_access_report(TEACH_TEAM, {**own_ok, "is_current": 0}, "view"))
        self.assertFalse(can_access_report(TEACH_TEAM, {**own_ok, "department_scope": None}, "view"))
        self.assertFalse(can_access_report(TEACH_TEAM, {**own_ok, "report_type": "psych_weekly"}, "view"))
        self.assertTrue(
            can_access_report(
                PSYCH_TEAM,
                {"report_type": "psych_weekly", "department_scope": "学生心理关怀中心", "is_formal": 1, "is_current": 1},
                "view",
            )
        )
        self.assertFalse(can_generate_report(TEACH_TEAM, "daily_summary", TEACH_TEAM.department))
        self.assertFalse(can_view_schedule(TEACH_TEAM, {"report_type": "daily_summary"}))
        self.assertFalse(can_modify_schedule(TEACH_TEAM, {"report_type": "daily_summary"}))

    def test_employee_and_student_denied(self):
        for actor in (EMPLOYEE, STUDENT):
            self.assertFalse(can_generate_report(actor, "daily_summary", None))
            self.assertFalse(can_access_report(actor, {"report_type": "daily_summary", "is_formal": 1, "is_current": 1}, "view"))
            self.assertFalse(can_view_schedule(actor, {"report_type": "daily_summary"}))
            self.assertFalse(can_modify_schedule(actor, {"report_type": "daily_summary"}))

    def test_normalize_scope(self):
        for value in (None, "", "   ", "*", "ALL", "all", "全公司"):
            self.assertIsNone(normalize_scope(value))
        self.assertEqual(normalize_scope(" 教务与学生服务部 "), "教务与学生服务部")


# ---------------------------------------------------------------------------
# schemas
# ---------------------------------------------------------------------------


class SchemaTests(unittest.TestCase):
    def test_preview_request_defaults_and_forbids_extra(self):
        req = ReportPreviewRequest(report_date="2026-11-02")
        self.assertEqual(req.report_type, "daily_summary")
        self.assertIsNone(req.department_scope)
        with self.assertRaises(ValidationError):
            ReportPreviewRequest(report_date="2026-11-02", unknown="x")
        with self.assertRaises(ValidationError):
            ReportPreviewRequest(report_date="2026-11-02", report_type="unknown")
        with self.assertRaises(ValidationError):
            ReportPreviewRequest(report_date="not-a-date")
        with self.assertRaises(ValidationError):
            TemplateConfig(title="x" * 121)
        with self.assertRaises(ValidationError):
            TemplateConfig(title="x", extra_field="y")

    def test_schedule_create_cron_and_strict_recipients(self):
        req = ScheduleCreateRequest(
            schedule_name="日报",
            report_type="daily_summary",
            schedule_cron="  0 17 * * 5  ",
            recipients=[2, 8],
        )
        self.assertEqual(req.schedule_cron, "0 17 * * 5")
        self.assertEqual(req.status, 1)
        for bad in ([True], [0], [-1], [], ["2"], [2.0], [None]):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                ScheduleCreateRequest(report_type="daily_summary", schedule_cron="0 17 * * 5", recipients=bad)
        for bad_status in (2, -1, True):
            with self.subTest(bad_status=bad_status), self.assertRaises(ValidationError):
                ScheduleCreateRequest(report_type="daily_summary", schedule_cron="0 17 * * 5", recipients=[2], status=bad_status)
        with self.assertRaises(ValidationError):
            ScheduleCreateRequest(report_type="daily_summary", schedule_cron="", recipients=[2])
        with self.assertRaises(ValidationError):
            ScheduleCreateRequest(report_type="daily_summary", schedule_cron="0 17 * * 5", recipients=[2], extra="no")

    def test_schedule_update_exclude_unset_and_validation(self):
        req = ScheduleUpdateRequest(status=0)
        self.assertEqual(req.model_dump(exclude_unset=True), {"status": 0})
        self.assertIsNone(req.recipients)
        self.assertEqual(ScheduleUpdateRequest(recipients=[2, 8]).recipients, [2, 8])
        self.assertEqual(ScheduleUpdateRequest(schedule_cron="  1 2 * * * ").schedule_cron, "1 2 * * *")
        for bad in ([True], [0], [-1], []):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                ScheduleUpdateRequest(recipients=bad)
        self.assertEqual(RerunReportRequest().template_config, None)
        self.assertEqual(RerunReportRequest(template_config={"title": " T "}).template_config.title, "T")


# ---------------------------------------------------------------------------
# notification client
# ---------------------------------------------------------------------------


class FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status
        self.headers = {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class NotificationTests(unittest.TestCase):
    def test_notification_url_join_and_override(self):
        s = make_settings(notification_base_url="http://127.0.0.1:8004/", notification_send_path="/api/wenhao/notify/send")
        self.assertEqual(s.notification_url, "http://127.0.0.1:8004/api/wenhao/notify/send")
        s2 = replace(s, notification_send_path="https://other.example/send")
        self.assertEqual(s2.notification_url, "https://other.example/send")
        self.assertEqual(make_settings().notification_url, "")

    def test_no_url_returns_explicit_stub_without_network(self):
        settings = make_settings()
        with patch.object(nc.urllib.request, "urlopen") as urlopen:
            result = nc.send_notification(
                settings,
                user_id=2,
                notification_type="report_failed",
                title="失败",
                content="原因",
                related_id=99,
            )
        self.assertEqual(result["status"], "stub")
        self.assertEqual(result["user_id"], 2)
        urlopen.assert_not_called()

    def test_notify_report_failure_deduplicates_and_handles_empty(self):
        settings = make_settings()
        with patch.object(nc.urllib.request, "urlopen") as urlopen:
            result = nc.notify_report_failure(
                settings, report_id=7, report_title="日报", error_message="校验失败", recipients=[2, 2, "9", True, -1, "bad"]
            )
        self.assertEqual(result["status"], "stub")
        self.assertEqual([r["user_id"] for r in result["results"]], [2, 9])
        self.assertIn("stub", result["error"])
        self.assertIn("user=2", result["error"])
        self.assertIn("user=9", result["error"])
        urlopen.assert_not_called()
        empty = nc.notify_report_failure(settings, report_id=7, report_title="日报", error_message="x", recipients=[])
        self.assertEqual(empty["status"], "failed")
        self.assertEqual(empty["results"], [])
        self.assertIn("没有可用告警接收人", empty["error"])

    def test_send_notification_posts_wenhao_payload_and_token(self):
        settings = make_settings(
            notification_base_url="http://127.0.0.1:8004/",
            notification_service_token="secret-token",
        )
        with patch.object(
            nc.urllib.request,
            "urlopen",
            return_value=FakeHTTPResponse(b'{"code":0,"message":"ok","data":{"id":1}}'),
        ) as urlopen:
            result = nc.send_notification(
                settings,
                user_id=2,
                notification_type="report_failed",
                title="报告失败",
                content="失败原因",
                target_url="/api/junjie/report/7",
                related_type="report_generation",
                related_id=7,
            )
        self.assertEqual(result["status"], "sent")
        self.assertEqual(result["response"]["code"], 0)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8004/api/wenhao/notify/send")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.headers.get("Authorization"), "Bearer secret-token")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["user_id"], 2)
        self.assertEqual(payload["notification_type"], "report_failed")
        self.assertEqual(payload["target_url"], "/api/junjie/report/7")
        self.assertEqual(payload["channels"], ["system", "wechat"])
        self.assertEqual(payload["related_type"], "report_generation")
        self.assertEqual(payload["related_id"], 7)

    def test_nonzero_code_is_failed_not_sent(self):
        settings = make_settings(notification_base_url="http://127.0.0.1:8004")
        with patch.object(nc.urllib.request, "urlopen", return_value=FakeHTTPResponse(b'{"code":5002,"message":"denied"}')):
            result = nc.send_notification(settings, user_id=2, notification_type="report_failed", title="t", content="c")
        self.assertEqual(result["status"], "failed")
        self.assertIn("5002", result["message"])

    def test_network_and_http_errors_are_returned_not_raised(self):
        settings = make_settings(notification_base_url="http://127.0.0.1:8004")
        with patch.object(nc.urllib.request, "urlopen", side_effect=urllib.error.URLError("refused")):
            result = nc.send_notification(settings, user_id=2, notification_type="report_failed", title="t", content="c")
        self.assertEqual(result["status"], "failed")
        self.assertIn("URLError", result["message"])
        http_error = urllib.error.HTTPError(
            "http://127.0.0.1:8004/x", 500, "server error", {}, io.BytesIO(b"boom")
        )
        with patch.object(nc.urllib.request, "urlopen", side_effect=http_error):
            result = nc.send_notification(settings, user_id=2, notification_type="report_failed", title="t", content="c")
        self.assertEqual(result["status"], "failed")
        self.assertIn("HTTP 500", result["message"])
        with patch.object(nc.urllib.request, "urlopen", return_value=FakeHTTPResponse(b"not-json")):
            result = nc.send_notification(settings, user_id=2, notification_type="report_failed", title="t", content="c")
        self.assertEqual(result["status"], "failed")
        self.assertIn("JSON", result["message"])

    def test_partial_failure_summary(self):
        settings = make_settings()
        with patch.object(
            nc,
            "send_notification",
            side_effect=[
                {"status": "sent", "user_id": 2, "message": "ok"},
                {"status": "failed", "user_id": 9, "message": "HTTP 500"},
            ],
        ):
            result = nc.notify_report_failure(
                settings, report_id=7, report_title="日报", error_message="原因", recipients=[2, 9]
            )
        self.assertEqual(result["status"], "partial")
        self.assertIn("user=9", result["error"])
        self.assertEqual(len(result["results"]), 2)


# ---------------------------------------------------------------------------
# export / rendering
# ---------------------------------------------------------------------------


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = build_sample_payload()
        cls.content = cls.payload["content"]

    def test_caliber_lines_include_window_sources_formulas_scope_and_notes(self):
        lines = exp.caliber_lines(self.content["header"]["sql_caliber"])
        labels = [label for label, _ in lines]
        self.assertIn("统计时间窗口", labels)
        self.assertIn("来源表", labels)
        self.assertIn("数据范围", labels)
        window = dict(lines)["统计时间窗口"]
        self.assertIn("2026-11-02", window)
        self.assertIn("2026-11-01", window)
        tables = dict(lines)["来源表"]
        self.assertIn("employee_daily_report", tables)
        self.assertIn("sys_user", tables)
        formula_labels = [label for label in labels if label.startswith("公式·")]
        self.assertEqual(len(formula_labels), 7)
        self.assertIn("应交人数", "\n".join(labels))
        self.assertTrue(any("占位项" in text for _, text in lines))

    def test_metric_display_scalar_and_list(self):
        metrics = {m["metric_key"]: m for m in self.content["summary"]["metrics"]}
        self.assertEqual(exp.metric_display(metrics["due_count"]), ("11", "人"))
        self.assertEqual(exp.metric_display(metrics["submission_rate"]), ("45.45", "%"))
        text, extra = exp.metric_display(metrics["unsubmitted_list"])
        self.assertEqual(text, "1 人")
        self.assertIn("林班主任", extra)
        self.assertEqual(exp.metric_name("not_a_metric"), "not_a_metric")

    def test_build_report_html_contains_caliber_and_escapes_user_text(self):
        html = exp.build_report_html(self.content)
        self.assertIn("统计口径", html)
        self.assertIn("2026-11-02", html)
        self.assertIn("employee_daily_report", html)
        self.assertIn("应交人数", html)
        self.assertIn("校验警告", html)
        self.assertIn("NO_BASELINE_DATA", html)
        malicious = dict(self.content)
        malicious["header"] = dict(self.content["header"], title="<script>alert(1)</script>", subtitle="<b>x</b>")
        escaped = exp.build_report_html(malicious)
        self.assertNotIn("<script>alert(1)</script>", escaped)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", escaped)
        self.assertNotIn("<b>x</b>", escaped)

    def test_missing_sql_caliber_is_rejected(self):
        broken = dict(self.content)
        broken["header"] = dict(self.content["header"])
        broken["header"].pop("sql_caliber", None)
        for func in (exp.build_report_html, exp.build_report_pdf, exp.build_report_xlsx):
            with self.subTest(func=func.__name__), self.assertRaises(ValueError):
                func(broken)

    def test_pdf_export_bytes_and_signature(self):
        raw = exp.build_report_pdf(self.content)
        self.assertTrue(raw.startswith(b"%PDF"))
        self.assertGreater(len(raw), 2000)
        self.assertGreaterEqual(raw.count(b"/Type /Page"), 2)
        self.assertIn(b"ReportLab Generated PDF", raw)

    def test_xlsx_export_sheets_caliber_and_values(self):
        raw = exp.build_report_xlsx(self.content)
        self.assertTrue(raw.startswith(b"PK"))
        wb = load_workbook(io.BytesIO(raw), data_only=True)
        self.assertEqual(wb.sheetnames, ["报告概览", "指标明细", "未提交名单"])
        overview = "\n".join(
            str(value)
            for row in wb["报告概览"].iter_rows(values_only=True)
            for value in row
            if value is not None
        )
        self.assertIn("统计口径", overview)
        self.assertIn("2026-11-02", overview)
        self.assertIn("employee_daily_report", overview)
        self.assertIn("应交人数", overview)
        self.assertIn("2026-11-01", overview)
        metric_rows = list(wb["指标明细"].iter_rows(values_only=True))
        self.assertEqual(len(metric_rows), 8)  # header + 7 metrics
        self.assertEqual(metric_rows[0][0], "metric_key")
        self.assertIn("员工日报汇总", overview)


# ---------------------------------------------------------------------------
# workflow pure helpers and payload contract
# ---------------------------------------------------------------------------


class WorkflowHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = build_sample_payload()

    def test_template_and_default_title_helpers(self):
        self.assertIsNone(wf._template_dict(None))
        self.assertIsNone(wf._template_dict({}))
        self.assertIsNone(wf._template_dict({"title": "   ", "footer": ""}))
        self.assertEqual(wf._template_dict(TemplateConfig(title=" T ", footer=" F ")), {"title": "T", "footer": "F"})
        self.assertEqual(wf._template_dict({"title": " A ", "subtitle": None, "footer": "B", "x": "y"}), {"title": "A", "footer": "B"})
        self.assertEqual(wf._template_json({"title": "中文"}), '{"title": "中文"}')
        self.assertEqual(wf._default_title("daily_summary", DAY), "员工日报汇总（2026-11-02）")
        self.assertIn("周", wf._default_title("weekly_summary", DAY))

    def test_lineage_where_uses_null_safe_scope(self):
        sql, params = wf._lineage_where("daily_summary", DAY, DAY, None)
        self.assertIn("department_scope IS NULL", sql)
        self.assertEqual(params, ["daily_summary", DAY, DAY])
        sql2, params2 = wf._lineage_where("daily_summary", DAY, DAY, "教务与学生服务部")
        self.assertIn("department_scope = %s", sql2)
        self.assertEqual(params2, ["daily_summary", DAY, DAY, "教务与学生服务部"])

    def test_decode_report_row_parses_json_and_flags(self):
        row = full_report_row()
        data = wf._decode_report_row(row)
        self.assertIsInstance(data["report_content"], dict)
        self.assertEqual(data["sql_caliber"]["statistical_window"]["start"], "2026-11-02")
        self.assertIsInstance(data["sql_stats"], dict)
        self.assertIs(data["is_formal"], True)
        self.assertIs(data["is_current"], True)
        self.assertEqual(data["stage"], "formal")
        self.assertNotIn("report_html", data)
        full = wf._decode_report_row(row, include_html=True, include_stats=False)
        self.assertEqual(full["report_html"], "<html>report</html>")
        self.assertNotIn("sql_stats", full)
        draft = wf._decode_report_row(full_report_row(is_formal=0, is_current=0, version_no=0))
        self.assertEqual(draft["stage"], "draft")
        failed = wf._decode_report_row(full_report_row(status="failed", is_formal=0, is_current=0, error_message="boom"))
        self.assertEqual(failed["stage"], "failed")
        self.assertEqual(failed["error_message"], "boom")
        bad = wf._decode_report_row({"id": 1, "report_content": "not-json", "sql_stats": "not-json"})
        self.assertEqual(bad["report_content"], "not-json")
        self.assertIsNone(bad["sql_caliber"])

    def test_build_daily_payload_contract_with_defaults(self):
        payload = self.payload
        content = payload["content"]
        header = content["header"]
        self.assertEqual(payload["title"], "员工日报汇总（2026-11-02）")
        self.assertEqual(header["subtitle"], "员工日报指标快照 · 统计口径与明细可追溯")
        self.assertIn("教育服务系统", header["footer"])
        self.assertEqual(header["report_type"], "daily_summary")
        self.assertEqual(header["report_type_label"], "员工日报汇总（日）")
        self.assertEqual(header["period_start"], "2026-11-02")
        self.assertEqual(header["scope_label"], "全公司")
        self.assertEqual(header["generated_by"], 1)
        self.assertEqual(header["generated_by_name"], "系统管理员")
        self.assertEqual(header["sql_caliber"], content["header"]["sql_caliber"])
        caliber = header["sql_caliber"]
        self.assertEqual(caliber["statistical_window"]["start"], "2026-11-02")
        self.assertEqual(caliber["statistical_window"]["end_at"], "2026-11-02 23:59:59")
        self.assertEqual(caliber["statistical_window"]["timezone"], "Asia/Shanghai")
        self.assertEqual(caliber["statistical_window"]["comparison_start"], "2026-11-01")
        self.assertEqual(caliber["source_tables"], ["employee_daily_report", "sys_organization", "sys_user"])
        self.assertEqual(len(caliber["formulas"]), 7)
        self.assertEqual(caliber["scope"], "全公司")
        summary = content["summary"]
        self.assertEqual(summary["metric_values"]["due_count"], 11)
        self.assertEqual(summary["metric_values"]["unsubmitted_list"], 1)
        self.assertEqual(len(summary["metrics"]), 7)
        text = "\n".join(summary["highlights"])
        self.assertIn("应交 11 人", text)
        self.assertIn("已提交 5 人", text)
        self.assertIn("未提交 6 人", text)
        self.assertIn("提交率 45.45%", text)
        self.assertIn("补交 5 人", text)
        self.assertIn("风险 2 条", text)
        self.assertIn("校验警告", text)
        self.assertIn("指标告警", text)
        snapshot = payload["snapshot"]
        self.assertEqual(snapshot["schema_version"], "junjie.m5-07.v1")
        self.assertEqual(snapshot["sql_caliber"], caliber)
        self.assertEqual(snapshot["validation"], content["validation"])
        self.assertEqual(payload["period_start"], DAY)
        self.assertEqual(payload["period_end"], DAY)
        self.assertIn("员工日报汇总（2026-11-02）", payload["html"])

    def test_build_daily_payload_custom_template_overrides_only_given_fields(self):
        payload = build_sample_payload({"title": "自定义标题", "subtitle": "   ", "footer": "自定义页脚"})
        header = payload["content"]["header"]
        self.assertEqual(payload["title"], "自定义标题")
        self.assertEqual(header["title"], "自定义标题")
        self.assertEqual(header["subtitle"], "员工日报指标快照 · 统计口径与明细可追溯")
        self.assertEqual(header["footer"], "自定义页脚")
        self.assertEqual(payload["content"]["header"]["template"], {"title": "自定义标题", "footer": "自定义页脚"})

    def test_normalize_implemented_request_permissions_and_scope(self):
        self.assertIsNone(wf._normalize_implemented_request(ADMIN, "daily_summary", None))
        self.assertIsNone(wf._normalize_implemented_request(MANAGER, "daily_summary", "全公司"))
        for actor, rtype, scope, expected in [
            (EMPLOYEE, "daily_summary", None, 4003),
            (STUDENT, "daily_summary", None, 4003),
            (MANAGER, "psych_weekly", None, 4003),
            (ADMIN, "weekly_summary", None, 4001),
            (ADMIN, "daily_summary", "教务与学生服务部", 4001),
            (MANAGER, "daily_summary", MANAGER.department, 4001),
            (ADMIN, "not_a_type", None, 4001),
        ]:
            with self.subTest(actor=actor.id, rtype=rtype, scope=scope):
                with self.assertRaises(ReportServiceError) as ctx:
                    wf._normalize_implemented_request(actor, rtype, scope)
                self.assertEqual(ctx.exception.code, expected)

    def test_require_actor_missing_and_delegation(self):
        with self.assertRaises(ReportServiceError) as ctx:
            wf.require_actor(make_settings(), None)
        self.assertEqual(ctx.exception.code, 4003)
        self.assertIn("已校验的操作人身份", ctx.exception.message)
        with patch.object(wf, "resolve_actor", return_value=ADMIN) as resolve:
            self.assertEqual(wf.require_actor(make_settings(), 1), ADMIN)
            resolve.assert_called_once()

    def test_cron_trigger_next_fire_and_schedule_runnable(self):
        settings = make_settings()
        trigger = wf._cron_trigger("0 17 * * 5", settings)
        self.assertEqual(trigger.timezone, ZoneInfo("Asia/Shanghai"))
        nxt = wf._next_fire("0 17 * * 5", settings)
        self.assertIsInstance(nxt, str)
        self.assertIn("T17:00:00+08:00", nxt)
        for bad in ("* * *", "", "61 * * * *", "not cron", "0 0 31 2 *"):
            with self.subTest(bad=bad):
                try:
                    wf._cron_trigger(bad, settings)
                except ReportServiceError as exc:
                    self.assertEqual(exc.code, 4001)
                else:
                    self.fail(f"expected invalid cron to be rejected: {bad!r}")
        self.assertIsNone(wf._next_fire("bad", settings))
        self.assertTrue(wf._schedule_runnable("daily_summary", None))
        self.assertFalse(wf._schedule_runnable("daily_summary", "教务与学生服务部"))
        self.assertFalse(wf._schedule_runnable("weekly_summary", None))

    def test_decode_schedule_row_flags_next_time_and_recipients(self):
        settings = make_settings()
        row = {
            "id": 2,
            "report_type": "daily_summary",
            "schedule_name": "日报",
            "schedule_cron": "0 17 * * 5",
            "recipients": "[2, 8]",
            "status": 1,
            "last_run_time": None,
            "template_config": '{"title": "T"}',
            "department_scope": None,
            "create_time": datetime(2026, 12, 18, 10, 0, 0),
            "update_time": None,
        }
        enabled = wf._decode_schedule_row(row, settings)
        self.assertEqual(enabled["recipients"], [2, 8])
        self.assertEqual(enabled["template_config"], {"title": "T"})
        self.assertEqual(enabled["status"], 1)
        self.assertTrue(enabled["supported"])
        self.assertIsNone(enabled["supported_note"])
        self.assertTrue(enabled["next_run_time"] and enabled["next_run_time"].endswith("T17:00:00+08:00"))
        paused = wf._decode_schedule_row({**row, "status": 0}, settings)
        self.assertFalse(paused["next_run_time"])
        unsupported = wf._decode_schedule_row({**row, "report_type": "customer_ops"}, settings)
        self.assertFalse(unsupported["supported"])
        self.assertIsNone(unsupported["next_run_time"])
        self.assertIn("尚未接入", unsupported["supported_note"])
        scoped = wf._decode_schedule_row({**row, "department_scope": "教务与学生服务部"}, settings)
        self.assertFalse(scoped["supported"])
        self.assertIn("全公司", scoped["supported_note"])
        bad_cron = wf._decode_schedule_row({**row, "schedule_cron": "* * *"}, settings)
        self.assertIsNone(bad_cron["next_run_time"])

    def test_validate_recipients_normalizes_and_rejects_bad_users(self):
        users = {
            1: {"id": 1, "user_type": "admin", "status": "normal"},
            2: {"id": 2, "user_type": "employee", "status": "normal"},
            4: {"id": 4, "user_type": "employee", "status": "disabled"},
            5: {"id": 5, "user_type": "student", "status": "normal"},
        }

        def handler(sql, params, cursor):
            self.assertIn("FROM sys_user WHERE id IN", sql)
            return [users[int(uid)] for uid in params if int(uid) in users]

        cur = FakeCursor(handler)
        self.assertEqual(wf._validate_recipients(cur, [2, 2, 1]), [2, 1])
        for bad in ([999], [5], [4], [0], [-1], [True], ["x"], []):
            with self.subTest(bad=bad), self.assertRaises(ReportServiceError) as ctx:
                wf._validate_recipients(cur, bad)
            self.assertEqual(ctx.exception.code, 4001)
        self.assertEqual(wf._validate_recipients_count([2, 2, "x", True, 9]), [2, 9])
        with self.assertRaises(ReportServiceError):
            wf._validate_recipients_count([])

    def test_next_version_and_demote_statements(self):
        def handler(sql, params, cursor):
            if "ORDER BY version_no DESC" in sql:
                self.assertIn("is_formal = 1", sql)
                self.assertIn("FOR UPDATE", sql)
                return {"id": 30, "version_no": 2}
            return []

        cur = FakeCursor(handler)
        self.assertEqual(wf._next_version(cur, "daily_summary", DAY, DAY, None), 3)
        sql, params = cur.executions[0]
        self.assertEqual(params, ("daily_summary", DAY, DAY))
        wf._demote_current(cur, "daily_summary", DAY, DAY, None, keep_id=31)
        sql, params = cur.executions[1]
        self.assertIn("SET is_current = 0", sql)
        self.assertIn("department_scope IS NULL", sql)
        self.assertIn("AND id <> %s", sql)
        self.assertEqual(params, ("daily_summary", DAY, DAY, 31))
        cur2 = FakeCursor(lambda s, p, c: {"version_no": 0} if "ORDER BY version_no DESC" in s else [])
        self.assertEqual(wf._next_version(cur2, "daily_summary", DAY, DAY, None), 1)


# ---------------------------------------------------------------------------
# workflow operations with fake DB doubles
# ---------------------------------------------------------------------------


class WorkflowOperationTests(unittest.TestCase):
    def test_preview_report_maps_request_to_draft_generation(self):
        settings = make_settings()
        req = ReportPreviewRequest(
            report_date="2026-11-02",
            template_config={"title": " T ", "footer": ""},
        )
        with patch.object(wf, "_create_generation", return_value={"id": 41}) as create:
            self.assertEqual(wf.preview_report(settings, ADMIN, req), {"id": 41})
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs["report_type"], "daily_summary")
        self.assertEqual(kwargs["day"], DAY)
        self.assertEqual(kwargs["template_config"], {"title": "T"})
        self.assertIsNone(kwargs["scope"])
        self.assertEqual(kwargs["generated_by"], 1)
        self.assertEqual(kwargs["generated_by_name"], ADMIN.real_name)
        self.assertEqual(kwargs["trigger_source"], "manual_preview")
        self.assertFalse(kwargs["formal"])
        self.assertIsNone(kwargs["confirmed_by"])
        self.assertEqual(kwargs["recipients"], [1])
        self.assertIsNone(kwargs["source_report_id"])
        self.assertIsNone(kwargs["schedule_id"])
        self.assertEqual(create.call_count, 1)
        with patch.object(wf, "_create_generation") as create2:
            with self.assertRaises(ReportServiceError) as ctx:
                wf.preview_report(settings, EMPLOYEE, req)
            self.assertEqual(ctx.exception.code, 4003)
            create2.assert_not_called()

    def test_rerun_report_reuses_or_overrides_template_and_marks_source(self):
        settings = make_settings()
        source = {
            "id": 31,
            "report_type": "daily_summary",
            "department_scope": None,
            "period_start": DAY,
            "period_end": DAY,
            "template_config": '{"title": "旧标题", "footer": "旧页脚"}',
        }
        cur = FakeCursor(lambda sql, params, cursor: source if "FROM report_generation WHERE id = %s" in sql else [])
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_create_generation", return_value={"id": 42}
        ) as create:
            self.assertEqual(wf.rerun_report(settings, ADMIN, 31), {"id": 42})
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs["template_config"], {"title": "旧标题", "footer": "旧页脚"})
        self.assertEqual(kwargs["source_report_id"], 31)
        self.assertEqual(kwargs["trigger_source"], "manual_rerun")
        self.assertFalse(kwargs["formal"])
        self.assertEqual(kwargs["recipients"], [1])
        self.assertEqual(kwargs["day"], DAY)
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_create_generation", return_value={"id": 43}
        ) as create2:
            wf.rerun_report(settings, ADMIN, 31, TemplateConfig(title="新标题"))
        self.assertEqual(create2.call_args.kwargs["template_config"], {"title": "新标题"})
        with patch.object(wf, "db_cursor", cursor_provider(cur)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.rerun_report(settings, TEACH_TEAM, 31)
            self.assertEqual(ctx.exception.code, 4003)
        missing_cur = FakeCursor(lambda sql, params, cursor: [])
        with patch.object(wf, "db_cursor", cursor_provider(missing_cur)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.rerun_report(settings, ADMIN, 999)
            self.assertEqual(ctx.exception.code, 4001)

    def test_confirm_report_assigns_next_version_and_demotes_previous_current(self):
        settings = make_settings()
        row = full_report_row(id=31, is_formal=0, is_current=0, version_no=0, confirmed_by=None, confirmed_at=None)

        def handler(sql, params, cursor):
            if "ORDER BY version_no DESC" in sql:
                return {"id": 30, "version_no": 1}
            if "FROM report_generation WHERE id = %s FOR UPDATE" in sql:
                return row
            if sql.startswith("UPDATE report_generation SET is_current = 0"):
                return []
            if sql.startswith("UPDATE report_generation SET version_no = %s, is_formal = 1"):
                return []
            raise AssertionError(f"unexpected SQL: {sql[:100]}")

        cur = FakeCursor(handler)
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "get_report_detail", return_value={"id": 31, "version_no": 2}
        ) as get_detail:
            result = wf.confirm_report(settings, ADMIN, 31)
        self.assertEqual(result["version_no"], 2)
        get_detail.assert_called_once_with(settings, ADMIN, 31)
        updates = [(s, p) for s, p in cur.executions if s.startswith("UPDATE report_generation SET")]
        self.assertEqual(len(updates), 2)
        self.assertIn("SET is_current = 0", updates[0][0])
        self.assertEqual(updates[0][1], ("daily_summary", DAY, DAY, 31))
        self.assertIn("SET version_no = %s, is_formal = 1, is_current = 1", updates[1][0])
        self.assertEqual(updates[1][1], (2, 1, 31))

    def test_confirm_rejects_already_formal_and_unauthorized_before_updates(self):
        settings = make_settings()
        formal_row = full_report_row(id=31, is_formal=1, is_current=1, version_no=1)
        cur = FakeCursor(lambda sql, params, cursor: formal_row if "FOR UPDATE" in sql else [])
        with patch.object(wf, "db_cursor", cursor_provider(cur)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.confirm_report(settings, ADMIN, 31)
            self.assertEqual(ctx.exception.code, 4001)
        self.assertFalse(any(sql.startswith("UPDATE report_generation") for sql, _ in cur.executions))
        draft = full_report_row(id=31, is_formal=0, is_current=0, version_no=0)
        cur2 = FakeCursor(lambda sql, params, cursor: draft if "FOR UPDATE" in sql else [])
        with patch.object(wf, "db_cursor", cursor_provider(cur2)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.confirm_report(settings, EMPLOYEE, 31)
            self.assertEqual(ctx.exception.code, 4003)
        self.assertFalse(any(sql.startswith("UPDATE report_generation") for sql, _ in cur2.executions))

    def test_list_reports_permission_sql_and_filters(self):
        settings = make_settings()

        def make_handler(recorder):
            def handler(sql, params, cursor):
                recorder.append((sql, params))
                if "SELECT COUNT(*) AS total" in sql:
                    return {"total": 0}
                return []
            return handler

        for actor, must_have, must_params in [
            (ADMIN, ["ORDER BY id DESC LIMIT %s OFFSET %s"], []),
            (
                MANAGER,
                [
                    "report_type IN (%s,%s,%s,%s)",
                    "(department_scope IS NULL OR department_scope = %s)",
                    "ORDER BY id DESC LIMIT %s OFFSET %s",
                ],
                [MANAGER.department],
            ),
            (
                TEACH_TEAM,
                [
                    "report_type IN (%s,%s)",
                    "department_scope = %s",
                    "is_formal = 1 AND is_current = 1",
                    "ORDER BY id DESC LIMIT %s OFFSET %s",
                ],
                [TEACH_TEAM.department],
            ),
        ]:
            with self.subTest(actor=actor.id):
                recorder = []
                cur = FakeCursor(make_handler(recorder))
                with patch.object(wf, "db_cursor", cursor_provider(cur)):
                    result = wf.list_reports(settings, actor, page=1, page_size=20)
                self.assertEqual(result["total"], 0)
                self.assertEqual(result["pages"], 0)
                sql, params = recorder[1]
                for clause in must_have:
                    self.assertIn(clause, sql)
                for value in must_params:
                    self.assertIn(value, params)
                self.assertEqual(params[-2:], (20, 0))
        recorder = []
        cur = FakeCursor(make_handler(recorder))
        with patch.object(wf, "db_cursor", cursor_provider(cur)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.list_reports(settings, EMPLOYEE)
            self.assertEqual(ctx.exception.code, 4003)
        self.assertEqual(recorder, [])
        with patch.object(wf, "db_cursor", cursor_provider(cur)):
            for kwargs in (
                {"page": 0},
                {"page_size": 101},
                {"status": "bad"},
                {"is_formal": 2},
                {"report_type": "bad"},
                {"start_date": "2026-11-03", "end_date": "2026-11-02"},
            ):
                with self.subTest(kwargs=kwargs), self.assertRaises(ReportServiceError) as ctx:
                    wf.list_reports(settings, ADMIN, **kwargs)
                self.assertEqual(ctx.exception.code, 4001)
        # Filter values are bound as parameters, not interpolated.
        recorder2 = []
        cur2 = FakeCursor(make_handler(recorder2))
        with patch.object(wf, "db_cursor", cursor_provider(cur2)):
            wf.list_reports(
                settings,
                ADMIN,
                report_type="daily_summary",
                status="completed",
                is_formal=1,
                is_current=1,
                department_scope="全公司",
                start_date="2026-11-01",
                end_date="2026-11-30",
                page=2,
                page_size=5,
            )
        sql, params = recorder2[1]
        self.assertIn("report_type = %s", sql)
        self.assertIn("department_scope IS NULL", sql)
        self.assertEqual(
            params,
            ("daily_summary", "completed", 1, 1, date(2026, 11, 1), date(2026, 11, 30), 5, 5),
        )

    def test_export_report_formal_current_bytes_and_filename(self):
        settings = make_settings()
        row = full_report_row(id=31, is_formal=1, is_current=1, status="completed")
        cur = FakeCursor(lambda sql, params, cursor: row if "FROM report_generation WHERE id = %s" in sql else [])
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "build_report_pdf", return_value=b"%PDF-test"
        ) as pdf, patch.object(wf, "build_report_xlsx", return_value=b"PK-test") as xlsx:
            result = wf.export_report(settings, ADMIN, 31, "pdf")
            self.assertEqual(result["content"], b"%PDF-test")
            self.assertEqual(result["media_type"], "application/pdf")
            self.assertEqual(result["filename"], "junjie_report_31_daily_summary_2026-11-02.pdf")
            self.assertEqual(result["format"], "pdf")
            pdf.assert_called_once()
            result2 = wf.export_report(settings, ADMIN, 31, "excel")
            self.assertEqual(result2["format"], "xlsx")
            self.assertEqual(result2["media_type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            xlsx.assert_called_once()
        with patch.object(wf, "db_cursor", cursor_provider(cur)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.export_report(settings, ADMIN, 31, "docx")
            self.assertEqual(ctx.exception.code, 4001)
        draft_row = full_report_row(id=31, is_formal=0, is_current=0, status="completed")
        cur_draft = FakeCursor(lambda sql, params, cursor: draft_row if "FROM report_generation WHERE id = %s" in sql else [])
        with patch.object(wf, "db_cursor", cursor_provider(cur_draft)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.export_report(settings, ADMIN, 31, "pdf")
            self.assertEqual(ctx.exception.code, 4001)
        with patch.object(wf, "db_cursor", cursor_provider(cur_draft)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.export_report(settings, EMPLOYEE, 31, "pdf")
            self.assertEqual(ctx.exception.code, 4003)

    def test_create_generation_success_draft_insert_params(self):
        settings = make_settings()
        built = build_sample_payload()
        inserted: dict[str, object] = {}

        def handler(sql, params, cursor):
            if sql.startswith("INSERT INTO report_generation"):
                cursor.lastrowid = 501
                inserted["params"] = params
                return []
            if "FROM report_generation WHERE id = %s" in sql:
                return full_report_row(
                    id=501,
                    report_title=built["title"],
                    report_content=json.dumps(built["content"], ensure_ascii=False),
                    report_html=built["html"],
                    period_start=DAY,
                    period_end=DAY,
                    generated_by=1,
                    status="completed",
                    error_message=None,
                    sql_stats=json.dumps(built["snapshot"], ensure_ascii=False),
                    version_no=0,
                    is_formal=0,
                    is_current=0,
                    source_report_id=None,
                    trigger_source="manual_preview",
                    schedule_id=None,
                    template_config=None,
                    department_scope=None,
                    confirmed_by=None,
                    confirmed_at=None,
                )
            raise AssertionError(f"unexpected SQL: {sql[:100]}")

        cur = FakeCursor(handler)
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_build_report_payload", return_value=built
        ):
            result = wf._create_generation(
                settings,
                report_type="daily_summary",
                day=DAY,
                template_config=None,
                scope=None,
                generated_by=1,
                generated_by_name="系统管理员",
                source_report_id=None,
                schedule_id=None,
                trigger_source="manual_preview",
                formal=False,
                confirmed_by=None,
                recipients=[1],
            )
        self.assertEqual(result["id"], 501)
        self.assertEqual(result["stage"], "draft")
        params = inserted["params"]
        self.assertEqual(params[0], "daily_summary")
        self.assertEqual(params[7], "completed")
        self.assertEqual(params[10], 0)
        self.assertEqual(params[11], 0)
        self.assertEqual(params[12], 0)
        self.assertEqual(params[14], "manual_preview")
        self.assertEqual(params[18], None)
        self.assertEqual(params[19], None)

    def test_create_generation_formal_allocates_next_version_and_retains_history(self):
        settings = make_settings()
        built = build_sample_payload()
        inserted: dict[str, object] = {}

        def handler(sql, params, cursor):
            if "ORDER BY version_no DESC" in sql:
                return {"id": 30, "version_no": 2}
            if sql.startswith("UPDATE report_generation SET is_current = 0"):
                return []
            if sql.startswith("INSERT INTO report_generation"):
                cursor.lastrowid = 601
                inserted["params"] = params
                return []
            if "FROM report_generation WHERE id = %s" in sql:
                return full_report_row(
                    id=601,
                    report_title=built["title"],
                    report_content=json.dumps(built["content"], ensure_ascii=False),
                    report_html=built["html"],
                    period_start=DAY,
                    period_end=DAY,
                    generated_by=1,
                    status="completed",
                    error_message=None,
                    sql_stats=json.dumps(built["snapshot"], ensure_ascii=False),
                    version_no=3,
                    is_formal=1,
                    is_current=1,
                    source_report_id=None,
                    trigger_source="manual_schedule",
                    schedule_id=9,
                    template_config=None,
                    department_scope=None,
                    confirmed_by=1,
                    confirmed_at=datetime(2026, 12, 18, 21, 0, 0),
                )
            raise AssertionError(f"unexpected SQL: {sql[:100]}")

        cur = FakeCursor(handler)
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_build_report_payload", return_value=built
        ):
            result = wf._create_generation(
                settings,
                report_type="daily_summary",
                day=DAY,
                template_config=None,
                scope=None,
                generated_by=1,
                generated_by_name="系统管理员",
                source_report_id=None,
                schedule_id=9,
                trigger_source="manual_schedule",
                formal=True,
                confirmed_by=1,
                recipients=[2, 8, 1],
            )
        self.assertEqual(result["id"], 601)
        self.assertEqual(result["version_no"], 3)
        self.assertTrue(result["is_formal"] and result["is_current"])
        params = inserted["params"]
        self.assertEqual(params[10], 3)
        self.assertEqual(params[11], 1)
        self.assertEqual(params[12], 1)
        self.assertEqual(params[15], 9)
        self.assertEqual(params[18], 1)
        self.assertIsInstance(params[19], datetime)
        # demote old current happens before insert
        self.assertTrue(any(sql.startswith("UPDATE report_generation SET is_current = 0") for sql, _ in cur.executions))
        self.assertLess(
            next(i for i, (sql, _) in enumerate(cur.executions) if sql.startswith("UPDATE report_generation SET is_current = 0")),
            next(i for i, (sql, _) in enumerate(cur.executions) if sql.startswith("INSERT INTO report_generation")),
        )

    def test_create_generation_failure_persists_failed_row_and_stub_alert(self):
        settings = make_settings()
        cur = FakeCursor(
            lambda sql, params, cursor: (
                setattr(cursor, "lastrowid", 777) or [] if sql.startswith("INSERT INTO report_generation") else []
            )
        )
        notify = {"status": "stub", "error": None, "results": [{"status": "stub", "user_id": 1}]}
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_build_report_payload", side_effect=ReportServiceError(4001, "日报数据校验未通过，已拦截", {"validation": {"status": "blocked"}})
        ), patch.object(wf, "notify_report_failure", return_value=notify) as notify_mock:
            with self.assertRaises(ReportServiceError) as ctx:
                wf._create_generation(
                    settings,
                    report_type="daily_summary",
                    day=date(2026, 11, 4),
                    template_config=None,
                    scope=None,
                    generated_by=1,
                    generated_by_name="系统管理员",
                    source_report_id=None,
                    schedule_id=None,
                    trigger_source="manual_preview",
                    formal=False,
                    confirmed_by=None,
                    recipients=[1],
                )
        error = ctx.exception
        self.assertEqual(error.code, 4001)
        self.assertEqual(error.data["report_id"], 777)
        self.assertEqual(error.data["status"], "failed")
        self.assertEqual(error.data["notification_status"], "stub")
        inserts = [params for sql, params in cur.executions if sql.startswith("INSERT INTO report_generation")]
        self.assertEqual(len(inserts), 1)
        p = inserts[0]
        self.assertEqual(p[0], "daily_summary")
        self.assertEqual(p[7], "failed")
        self.assertIn("校验未通过", p[8])
        self.assertEqual(p[10], 0)
        self.assertEqual(p[11], 0)
        self.assertEqual(p[12], 0)
        self.assertEqual(p[13], None)
        self.assertEqual(p[14], "manual_preview")
        self.assertEqual(p[16], None)
        self.assertEqual(p[17], None)
        self.assertIsNone(p[20])
        notify_mock.assert_called_once()
        self.assertEqual(notify_mock.call_args.kwargs["report_id"], 777)
        self.assertEqual(notify_mock.call_args.kwargs["recipients"], [1])
        updates = [(sql, params) for sql, params in cur.executions if sql.startswith("UPDATE report_generation SET notification_status")]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][1][0], "stub")
        self.assertEqual(updates[0][1][2], 777)

    def test_create_generation_failure_if_failed_row_insert_itself_fails(self):
        settings = make_settings()

        def handler(sql, params, cursor):
            if sql.startswith("INSERT INTO report_generation"):
                raise RuntimeError("db write failed")
            return []

        cur = FakeCursor(handler)
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_build_report_payload", side_effect=RuntimeError("unexpected")
        ), patch.object(wf, "notify_report_failure") as notify_mock:
            with self.assertRaises(ReportServiceError) as ctx:
                wf._create_generation(
                    settings,
                    report_type="daily_summary",
                    day=DAY,
                    template_config=None,
                    scope=None,
                    generated_by=1,
                    generated_by_name="系统管理员",
                    source_report_id=None,
                    schedule_id=None,
                    trigger_source="manual_preview",
                    formal=False,
                    confirmed_by=None,
                    recipients=[1],
                )
        self.assertEqual(ctx.exception.code, 5000)
        self.assertIsNone(ctx.exception.data["report_id"])
        self.assertEqual(ctx.exception.data["notification_status"], "failed")
        notify_mock.assert_not_called()

    def test_create_generation_failure_from_unexpected_error_uses_internal_code(self):
        settings = make_settings()
        cur = FakeCursor(
            lambda sql, params, cursor: (
                setattr(cursor, "lastrowid", 778) or [] if sql.startswith("INSERT INTO report_generation") else []
            )
        )
        notify = {"status": "failed", "error": "user=1 通知接口调用异常：URLError", "results": []}
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_build_report_payload", side_effect=RuntimeError("boom")
        ), patch.object(wf, "notify_report_failure", return_value=notify):
            with self.assertRaises(ReportServiceError) as ctx:
                wf._create_generation(
                    settings,
                    report_type="daily_summary",
                    day=DAY,
                    template_config={"title": "T"},
                    scope=None,
                    generated_by=1,
                    generated_by_name="系统管理员",
                    source_report_id=30,
                    schedule_id=9,
                    trigger_source="manual_rerun",
                    formal=False,
                    confirmed_by=None,
                    recipients=[1],
                )
        self.assertEqual(ctx.exception.code, 5000)
        self.assertEqual(ctx.exception.data["report_id"], 778)
        self.assertEqual(ctx.exception.data["notification_status"], "failed")
        p = [params for sql, params in cur.executions if sql.startswith("INSERT INTO report_generation")][0]
        self.assertEqual(p[7], "failed")
        self.assertIn("RuntimeError: boom", p[8])
        self.assertEqual(p[1], "T")
        self.assertEqual(p[13], 30)
        self.assertEqual(p[14], "manual_rerun")
        self.assertEqual(p[15], 9)

    def test_execute_schedule_scheduled_and_manual_run_variants(self):
        settings = make_settings()
        sched_row = {
            "id": 9,
            "report_type": "daily_summary",
            "schedule_cron": "15 20 * * 1-5",
            "recipients": "[2, 8]",
            "status": 1,
            "template_config": '{"title": "T"}',
            "department_scope": None,
        }
        cur = FakeCursor(
            lambda sql, params, cursor: (
                sched_row if "FROM report_schedule WHERE id = %s" in sql and not sql.startswith("UPDATE") else []
            )
        )
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_today", return_value=DAY
        ), patch.object(wf, "_create_generation", return_value={"id": 80}) as create:
            result = wf.execute_schedule(settings, 9, actor=None)
        self.assertEqual(result, {"id": 80})
        kwargs = create.call_args.kwargs
        self.assertEqual(kwargs["day"], DAY)
        self.assertEqual(kwargs["report_type"], "daily_summary")
        self.assertEqual(kwargs["template_config"], {"title": "T"})
        self.assertTrue(kwargs["formal"])
        self.assertEqual(kwargs["trigger_source"], "scheduled")
        self.assertIsNone(kwargs["generated_by"])
        self.assertEqual(kwargs["generated_by_name"], "系统调度")
        self.assertIsNone(kwargs["confirmed_by"])
        self.assertEqual(kwargs["recipients"], [2, 8])
        self.assertEqual(kwargs["schedule_id"], 9)
        self.assertTrue(any(sql.startswith("UPDATE report_schedule SET last_run_time") for sql, _ in cur.executions))
        cur2 = FakeCursor(
            lambda sql, params, cursor: (
                sched_row if "FROM report_schedule WHERE id = %s" in sql and not sql.startswith("UPDATE") else []
            )
        )
        with patch.object(wf, "db_cursor", cursor_provider(cur2)), patch.object(
            wf, "_today", return_value=DAY
        ), patch.object(wf, "_create_generation", return_value={"id": 81}) as create2:
            wf.execute_schedule(settings, 9, actor=ADMIN)
        kwargs2 = create2.call_args.kwargs
        self.assertEqual(kwargs2["trigger_source"], "manual_schedule")
        self.assertEqual(kwargs2["generated_by"], 1)
        self.assertEqual(kwargs2["generated_by_name"], ADMIN.real_name)
        self.assertEqual(kwargs2["confirmed_by"], 1)
        self.assertEqual(kwargs2["recipients"], [2, 8, 1])

    def test_execute_schedule_updates_last_run_even_on_failure(self):
        settings = make_settings()
        sched_row = {
            "id": 9,
            "report_type": "daily_summary",
            "recipients": "[2, 8]",
            "status": 1,
            "template_config": None,
            "department_scope": None,
        }
        cur = FakeCursor(
            lambda sql, params, cursor: (
                sched_row if "FROM report_schedule WHERE id = %s" in sql and not sql.startswith("UPDATE") else []
            )
        )
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_create_generation", side_effect=ReportServiceError(4001, "blocked", {"report_id": 5})
        ):
            with self.assertRaises(ReportServiceError):
                wf.execute_schedule(settings, 9, actor=None)
        self.assertTrue(any(sql.startswith("UPDATE report_schedule SET last_run_time") for sql, _ in cur.executions))

    def test_run_schedule_now_requires_modify_permission_and_supported_type(self):
        settings = make_settings()
        allowed_row = {
            "id": 9,
            "report_type": "daily_summary",
            "recipients": "[2]",
            "status": 1,
            "template_config": None,
            "department_scope": None,
        }
        cur = FakeCursor(
            lambda sql, params, cursor: (
                allowed_row if "FROM report_schedule WHERE id = %s" in sql and not sql.startswith("UPDATE") else []
            )
        )
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(
            wf, "_create_generation", return_value={"id": 1}
        ) as create:
            self.assertEqual(wf.run_schedule_now(settings, ADMIN, 9), {"id": 1})
            create.assert_called_once()
        with patch.object(wf, "db_cursor", cursor_provider(cur)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.run_schedule_now(settings, TEACH_TEAM, 9)
            self.assertEqual(ctx.exception.code, 4003)
        unsupported = {**allowed_row, "report_type": "weekly_summary"}
        cur2 = FakeCursor(
            lambda sql, params, cursor: (
                unsupported if "FROM report_schedule WHERE id = %s" in sql else []
            )
        )
        with patch.object(wf, "db_cursor", cursor_provider(cur2)):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.run_schedule_now(settings, ADMIN, 9)
            self.assertEqual(ctx.exception.code, 4001)

    def test_schedule_create_and_update_validate_and_reload(self):
        settings = make_settings()

        def make_cursor():
            schedule_store = {
                "row": {
                    "id": 20,
                    "report_type": "daily_summary",
                    "schedule_name": "旧",
                    "schedule_cron": "0 10 * * *",
                    "recipients": "[2]",
                    "status": 0,
                    "template_config": None,
                    "department_scope": None,
                }
            }

            def handler(sql, params, cursor):
                if sql.startswith("SELECT id, user_type, status FROM sys_user"):
                    return [{"id": int(uid), "user_type": "employee", "status": "normal"} for uid in params]
                if sql.startswith("SELECT id FROM sys_organization"):
                    return {"id": 3}
                if sql.startswith("INSERT INTO report_schedule"):
                    cursor.lastrowid = 20
                    return []
                if sql.startswith("UPDATE report_schedule"):
                    return []
                if "FROM report_schedule WHERE id = %s" in sql:
                    return schedule_store["row"]
                return []

            return FakeCursor(handler)

        cur = make_cursor()
        payload = ScheduleCreateRequest(
            schedule_name="  ",
            report_type="daily_summary",
            schedule_cron=" 0 10 * * * ",
            recipients=[2],
            status=0,
        )
        with patch.object(wf, "db_cursor", cursor_provider(cur)), patch.object(wf, "_reload_jobs_safely") as reload_jobs:
            result = wf.create_schedule(settings, ADMIN, payload)
        self.assertEqual(result["id"], 20)
        reload_jobs.assert_called_once()
        insert_params = [params for sql, params in cur.executions if sql.startswith("INSERT INTO report_schedule")][0]
        self.assertEqual(insert_params[0], "daily_summary")
        self.assertEqual(insert_params[1], "员工日报汇总（日）定时任务")
        self.assertEqual(insert_params[2], "0 10 * * *")
        self.assertEqual(insert_params[3], "[2]")
        self.assertEqual(insert_params[4], 0)
        # employee, manager psych, daily scoped are denied before any DB mutation
        with patch.object(wf, "db_cursor", cursor_provider(make_cursor())), patch.object(wf, "_reload_jobs_safely"):
            for actor, rtype, extra, code in [
                (EMPLOYEE, "daily_summary", {}, 4003),
                (MANAGER, "psych_weekly", {}, 4003),
                (MANAGER, "daily_summary", {"department_scope": MANAGER.department}, 4001),
                (ADMIN, "daily_summary", {"department_scope": "教务与学生服务部"}, 4001),
            ]:
                with self.subTest(actor=actor.id, rtype=rtype, extra=extra):
                    try:
                        wf.create_schedule(
                            settings,
                            actor,
                            ScheduleCreateRequest(
                                report_type=rtype, schedule_cron="0 10 * * *", recipients=[2], **extra
                            ),
                        )
                    except ReportServiceError as exc:
                        self.assertEqual(exc.code, code)
                    else:
                        self.fail("expected unauthorized/invalid schedule to be rejected")
        # update with empty payload / invalid cron / valid fields
        cur_update = make_cursor()
        with patch.object(wf, "db_cursor", cursor_provider(cur_update)), patch.object(wf, "_reload_jobs_safely") as reload2:
            with self.assertRaises(ReportServiceError) as ctx:
                wf.update_schedule(settings, ADMIN, 20, ScheduleUpdateRequest())
            self.assertEqual(ctx.exception.code, 4001)
            reload2.assert_not_called()
        with patch.object(wf, "db_cursor", cursor_provider(make_cursor())), patch.object(wf, "_reload_jobs_safely"):
            with self.assertRaises(ReportServiceError) as ctx:
                wf.update_schedule(settings, ADMIN, 20, ScheduleUpdateRequest(schedule_cron="bad cron"))
            self.assertEqual(ctx.exception.code, 4001)
        cur_update2 = make_cursor()
        with patch.object(wf, "db_cursor", cursor_provider(cur_update2)), patch.object(wf, "_reload_jobs_safely") as reload3:
            wf.update_schedule(
                settings,
                ADMIN,
                20,
                ScheduleUpdateRequest(schedule_cron=" 15 20 * * 1-5 ", recipients=[2, 8], status=1),
            )
            reload3.assert_called_once()
        upd = [(sql, params) for sql, params in cur_update2.executions if sql.startswith("UPDATE report_schedule")]
        self.assertEqual(len(upd), 1)
        self.assertIn("schedule_cron = %s", upd[0][0])
        self.assertIn("recipients = %s", upd[0][0])
        self.assertIn("status = %s", upd[0][0])
        self.assertEqual(upd[0][1][:3], ("15 20 * * 1-5", "[2, 8]", 1))

    def test_update_schedule_rejects_manager_type_change_and_never_firing_cron(self):
        settings = make_settings()
        row = {
            "id": 21,
            "report_type": "daily_summary",
            "schedule_name": "旧",
            "schedule_cron": "0 10 * * *",
            "recipients": "[2]",
            "status": 1,
            "template_config": None,
            "department_scope": None,
        }

        def handler(sql, params, cursor):
            if "FROM report_schedule WHERE id = %s" in sql and not sql.startswith("UPDATE"):
                return row
            return []

        forbidden_cur = FakeCursor(handler)
        with patch.object(wf, "db_cursor", cursor_provider(forbidden_cur)), patch.object(
            wf, "_reload_jobs_safely"
        ) as reload_jobs:
            with self.assertRaises(ReportServiceError) as ctx:
                wf.update_schedule(settings, MANAGER, 21, ScheduleUpdateRequest(report_type="psych_weekly"))
        self.assertEqual(ctx.exception.code, 4003)
        self.assertFalse(any(sql.startswith("UPDATE report_schedule") for sql, _ in forbidden_cur.executions))
        reload_jobs.assert_not_called()

        bad_cron_cur = FakeCursor(handler)
        with patch.object(wf, "db_cursor", cursor_provider(bad_cron_cur)), patch.object(
            wf, "_reload_jobs_safely"
        ) as reload2:
            with self.assertRaises(ReportServiceError) as ctx:
                wf.update_schedule(settings, ADMIN, 21, ScheduleUpdateRequest(schedule_cron="0 0 31 2 *"))
        self.assertEqual(ctx.exception.code, 4001)
        self.assertFalse(any(sql.startswith("UPDATE report_schedule") for sql, _ in bad_cron_cur.executions))
        reload2.assert_not_called()


# ---------------------------------------------------------------------------
# APScheduler module (fake scheduler, no threads)
# ---------------------------------------------------------------------------


class FakeJob:
    def __init__(self, job_id: str, name: str = "job", next_run_time=None) -> None:
        self.id = job_id
        self.name = name
        self.next_run_time = next_run_time


class FakeScheduler:
    def __init__(self, jobs=None, running=True):
        self.jobs = list(jobs or [])
        self.running = running
        self.added = []
        self.removed = []

    def get_jobs(self):
        return list(self.jobs)

    def remove_job(self, job_id):
        self.removed.append(job_id)

    def add_job(self, func, **kwargs):
        self.added.append((func, kwargs))


class SchedulerTests(unittest.TestCase):
    def test_start_scheduler_disabled_returns_false(self):
        settings = make_settings(report_scheduler_enabled=False)
        with patch.object(sched, "BackgroundScheduler") as bg:
            self.assertFalse(sched.start_scheduler(settings))
            bg.assert_not_called()

    def test_refresh_jobs_registers_only_supported_enabled_company_wide_daily(self):
        settings = make_settings()
        rows = [
            {"id": 2, "report_type": "daily_summary", "schedule_cron": "0 17 * * 5", "status": 1, "department_scope": None},
            {"id": 6, "report_type": "daily_summary", "schedule_cron": "0 19 * * 1-5", "status": 1, "department_scope": None},
            {"id": 1, "report_type": "customer_ops", "schedule_cron": "0 18 * * 1-5", "status": 1, "department_scope": None},
            {"id": 7, "report_type": "daily_summary", "schedule_cron": "0 17 * * 5", "status": 1, "department_scope": "教务与学生服务部"},
            {"id": 8, "report_type": "daily_summary", "schedule_cron": "bad cron", "status": 1, "department_scope": None},
        ]
        cur = FakeCursor(lambda sql, params, cursor: rows)
        fake = FakeScheduler(
            jobs=[
                FakeJob("junjie-report-schedule-99"),
                FakeJob("unrelated-job"),
            ]
        )
        with patch.object(sched, "db_cursor", cursor_provider(cur)), patch.object(sched, "_scheduler", fake):
            sched._refresh_jobs(settings)
        self.assertEqual(fake.removed, ["junjie-report-schedule-99"])
        added = {kwargs["id"]: (func, kwargs) for func, kwargs in fake.added}
        self.assertEqual(set(added), {"junjie-report-schedule-2", "junjie-report-schedule-6"})
        for job_id, (func, kwargs) in added.items():
            self.assertIs(func, sched._run_scheduled_job)
            self.assertEqual(kwargs["args"], [int(job_id.rsplit("-", 1)[1])])
            self.assertTrue(kwargs["replace_existing"])
            self.assertTrue(kwargs["coalesce"])
            self.assertEqual(kwargs["max_instances"], 1)
            self.assertEqual(kwargs["trigger"].timezone, ZoneInfo("Asia/Shanghai"))

    def test_refresh_jobs_survives_db_failure(self):
        settings = make_settings()

        def bad_db(_settings):
            raise RuntimeError("db down")

        fake = FakeScheduler(jobs=[FakeJob("junjie-report-schedule-2")])
        with patch.object(sched, "db_cursor", bad_db), patch.object(sched, "_scheduler", fake):
            sched._refresh_jobs(settings)
        self.assertEqual(fake.added, [])
        self.assertEqual(fake.removed, [])

    def test_reload_scheduler_not_started_is_safe_no_unbound_error(self):
        settings = make_settings()
        with patch.object(sched, "_scheduler", None), patch.object(sched, "_scheduler_settings", settings):
            sched.reload_scheduler()
            sched.reload_scheduler(settings)
        disabled = make_settings(report_scheduler_enabled=False)
        with patch.object(sched, "_scheduler_settings", disabled), patch.object(sched, "_refresh_jobs") as refresh:
            sched.reload_scheduler()
            refresh.assert_not_called()

    def test_run_scheduled_job_delegates_and_swallows_errors(self):
        settings = make_settings()
        with patch.object(sched, "_scheduler_settings", settings), patch(
            "services.report_workflow.execute_schedule", return_value={"id": 1}
        ) as execute:
            sched._run_scheduled_job(9)
        execute.assert_called_once_with(settings, 9, actor=None)
        with patch.object(sched, "_scheduler_settings", settings), patch(
            "services.report_workflow.execute_schedule", side_effect=RuntimeError("boom")
        ) as execute2:
            sched._run_scheduled_job(9)  # must not raise into APScheduler worker
        execute2.assert_called_once_with(settings, 9, actor=None)

    def test_get_scheduler_status_reports_jobs(self):
        settings = make_settings()
        tz = ZoneInfo("Asia/Shanghai")
        next_time = datetime(2026, 12, 19, 17, 0, tzinfo=tz)
        fake = FakeScheduler(
            jobs=[
                FakeJob("junjie-report-schedule-2", "report-schedule-2", next_time),
                FakeJob("other-job", "other", next_time),
            ]
        )
        with patch.object(sched, "_scheduler", fake), patch.object(sched, "_scheduler_settings", settings):
            status = sched.get_scheduler_status(settings)
        self.assertEqual(
            status,
            {
                "enabled": True,
                "running": True,
                "timezone": "Asia/Shanghai",
                "job_count": 1,
                "jobs": [
                    {
                        "id": "junjie-report-schedule-2",
                        "schedule_id": 2,
                        "name": "report-schedule-2",
                        "next_run_time": "2026-12-19T17:00:00+08:00",
                    }
                ],
            },
        )
        with patch.object(sched, "_scheduler", None), patch.object(sched, "_scheduler_settings", settings):
            stopped = sched.get_scheduler_status()
        self.assertFalse(stopped["running"])
        self.assertEqual(stopped["job_count"], 0)
        self.assertEqual(stopped["jobs"], [])

    def test_shutdown_scheduler_calls_shutdown_and_clears_global(self):
        class FakeShutdownScheduler(FakeScheduler):
            def __init__(self):
                super().__init__(running=True)
                self.shutdown_called = False

            def shutdown(self, wait=False):
                self.shutdown_called = True
                self.running = False
                self.shutdown_wait = wait

        fake = FakeShutdownScheduler()
        with patch.object(sched, "_scheduler", fake):
            sched.shutdown_scheduler()
        self.assertTrue(fake.shutdown_called)
        self.assertFalse(fake.shutdown_wait)
        self.assertIsNone(sched._scheduler)


if __name__ == "__main__":
    unittest.main()
