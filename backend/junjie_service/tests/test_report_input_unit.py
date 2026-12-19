"""Unit tests for M5-02 Dify input assembly (no live database required)."""

from __future__ import annotations

import json
import sys
import unittest
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from config import Settings  # noqa: E402
from routers import report as report_router  # noqa: E402
from services import report_input_service as input_service  # noqa: E402
from services.report_service import (  # noqa: E402
    METRIC_KEYS,
    ReportServiceError,
    ReportValidationError,
)

DAY = date(2026, 11, 2)


def make_settings() -> Settings:
    return Settings(
        mysql_host="127.0.0.1",
        mysql_port=3306,
        mysql_database="education_service",
        mysql_user="root",
        mysql_password="",
    )


def fake_metrics(**overrides):
    values = {
        "due_count": 11,
        "submitted_count": 2,
        "unsubmitted_count": 9,
        "supplement_count": 1,
        "submission_rate": 18.18,
        "risk_count": 1,
        "unsubmitted_list": [],
    }
    values.update(overrides)
    return {
        "report_date": DAY.isoformat(),
        "previous_date": "2026-11-01",
        "metrics": [
            {
                "metric_key": key,
                "value": values[key],
                "unit": "人" if key != "submission_rate" else "%",
                "formula": "静态指标定义",
                "source_table": "employee_daily_report",
                "time_range": DAY.isoformat(),
                "drilldown_query": "/api/junjie/report/drilldown?metric_key=x&report_date=2026-11-02",
            }
            for key in METRIC_KEYS
        ],
        "validation": {"status": "ok", "warnings": [], "alerts": []},
    }


def sample_rows():
    return [
        {
            "report_id": 232,
            "employee_id": 3,
            "employee_name": "林班主任",
            "department": "教务与学生服务部",
            "report_date": DAY,
            "submitted_at": datetime(2026, 11, 3, 9, 26, 0),
            "content": "今日完成：核对考勤。问题与风险：预约冲突。明日计划：协调时段。",
            "key_progress": ["核对考勤", "整理名单"],
            "risks": ["预约冲突"],
            "next_plan": "协调时段",
        },
        {
            "report_id": Decimal("235"),
            "employee_id": 9,
            "employee_name": "曹顾问",
            "department": "国际留学与市场销售部",
            "report_date": "2026-11-02",
            "submitted_at": "2026-11-02 17:42:00",
            "content": "今日完成：接待家长。问题与风险：无重大风险。明日计划：回访。",
            "key_progress": None,
            "risks": None,
            "next_plan": "回访",
        },
    ]


class FakeCursor:
    def __init__(self, report_rows, on_report_query=None):
        self.report_rows = report_rows
        self.on_report_query = on_report_query
        self.executions = []
        self._rows = []

    def execute(self, sql, params=None):
        self.executions.append((sql, params))
        if sql == input_service.REPORTS_INPUT_SQL:
            if self.on_report_query is not None:
                self.on_report_query(params)
            self._rows = list(self.report_rows)
        else:
            self._rows = []
        return len(self._rows)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


@contextmanager
def fake_db(cursor):
    @contextmanager
    def _cursor_context(_settings):
        yield cursor

    with patch.object(
        input_service, "db_cursor", side_effect=_cursor_context
    ):
        yield cursor


class InputAssemblyTests(unittest.TestCase):
    def test_contract_has_exactly_four_string_inputs(self):
        cursor = FakeCursor(sample_rows())
        with fake_db(cursor), patch.object(
            input_service, "_build_daily_result", return_value=fake_metrics()
        ) as builder:
            result = input_service.get_m5_02_input(make_settings(), DAY)
            builder.assert_called_once()
        self.assertEqual(
            list(result),
            ["date_range", "sql_stats", "reports_json", "unsubmitted_count"],
        )
        self.assertTrue(all(isinstance(value, str) for value in result.values()))
        self.assertEqual(result["date_range"], "2026-11-02")
        self.assertEqual(result["unsubmitted_count"], "9")
        stats = json.loads(result["sql_stats"])
        self.assertEqual(
            list(stats),
            [
                "report_date",
                "due_count",
                "submitted_count",
                "unsubmitted_count",
                "supplement_count",
                "submission_rate",
                "risk_count",
            ],
        )
        self.assertEqual(stats["report_date"], "2026-11-02")
        self.assertEqual(stats["due_count"], 11)
        self.assertEqual(stats["submission_rate"], 18.18)
        reports = json.loads(result["reports_json"])
        self.assertEqual(len(reports), 2)
        self.assertEqual(len(reports), stats["submitted_count"])

    def test_report_fields_are_real_submitted_text_and_keep_traceability(self):
        cursor = FakeCursor(sample_rows())
        with fake_db(cursor), patch.object(
            input_service, "_build_daily_result", return_value=fake_metrics()
        ):
            reports = json.loads(
                input_service.get_m5_02_input(make_settings(), DAY)["reports_json"]
            )
        first, second = reports
        self.assertEqual(first["report_id"], 232)
        self.assertEqual(first["employee_id"], 3)
        self.assertEqual(first["employee_name"], "林班主任")
        self.assertEqual(first["department"], "教务与学生服务部")
        self.assertEqual(first["report_date"], "2026-11-02")
        self.assertEqual(first["completed_today"], "核对考勤；整理名单")
        self.assertEqual(first["key_progress"], ["核对考勤", "整理名单"])
        self.assertEqual(first["issues_and_risks"], ["预约冲突"])
        self.assertEqual(first["risks"], ["预约冲突"])
        self.assertEqual(first["tomorrow_plan"], "协调时段")
        self.assertEqual(
            first["content"],
            "今日完成：核对考勤。问题与风险：预约冲突。明日计划：协调时段。",
        )
        self.assertIsNone(first["coordination_needed"])
        # No progress list: use actual content; never invent completion text.
        self.assertEqual(
            second["completed_today"],
            "今日完成：接待家长。问题与风险：无重大风险。明日计划：回访。",
        )
        self.assertEqual(second["key_progress"], [])
        self.assertEqual(second["issues_and_risks"], [])
        for report in reports:
            for forbidden in (
                "contact_info",
                "wechat_openid",
                "password_hash",
                "raw_content",
            ):
                self.assertNotIn(forbidden, report)

    def test_datetime_and_decimal_rows_are_normalized_for_json(self):
        # _report_item / _json_safe handle values handed over by a DB driver.
        raw = input_service._report_item(sample_rows()[0])
        self.assertEqual(raw["submitted_at"], "2026-11-03 09:26:00")
        self.assertEqual(raw["report_date"], "2026-11-02")
        self.assertEqual(raw["report_id"], 232)

    def test_json_list_accepts_native_and_string_values(self):
        cases = [
            (None, []),
            ("", []),
            ("[]", []),
            ('["a", "b"]', ["a", "b"]),
            (["x"], ["x"]),
            ("单个风险说明", ["单个风险说明"]),
            ('"标量"', ["标量"]),
            ({"key": "value"}, [{"key": "value"}]),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(input_service._json_list(value), expected)

    def test_report_query_is_parameterized_read_only_and_status_scoped(self):
        sql = input_service.REPORTS_INPUT_SQL
        normalized = " ".join(sql.split()).upper()
        self.assertTrue(normalized.startswith("SELECT "))
        self.assertNotIn("SELECT *", normalized)
        for keyword in (
            "INSERT ",
            "UPDATE ",
            "DELETE ",
            "REPLACE ",
            "DROP ",
            "ALTER ",
            "TRUNCATE ",
            "FOR UPDATE",
        ):
            self.assertNotIn(keyword, normalized)
        self.assertIn("R.REPORT_DATE = %S", normalized)
        self.assertIn("R.STATUS = 'SUBMITTED'", normalized)
        self.assertIn("U.USER_TYPE = 'EMPLOYEE'", normalized)
        self.assertIn("U.STATUS = 'NORMAL'", normalized)
        self.assertIn("O.STATUS = 1", normalized)

    def test_queries_metrics_first_then_reports_with_bound_day(self):
        calls = []
        cursor = FakeCursor(sample_rows(), on_report_query=lambda params: calls.append(params))

        def metrics_side_effect(cur, day):
            self.assertIs(cur, cursor)
            self.assertEqual(day, DAY)
            calls.append("metrics")
            return fake_metrics()

        with fake_db(cursor), patch.object(
            input_service, "_build_daily_result", side_effect=metrics_side_effect
        ):
            input_service.get_m5_02_input(make_settings(), DAY)
        self.assertEqual(calls, ["metrics", (DAY,)])
        self.assertEqual(len(cursor.executions), 1)
        self.assertEqual(cursor.executions[0], (input_service.REPORTS_INPUT_SQL, (DAY,)))

    def test_count_mismatch_fails_closed(self):
        cursor = FakeCursor(sample_rows())  # 2 rows, metric says 5
        with fake_db(cursor), patch.object(
            input_service, "_build_daily_result",
            return_value=fake_metrics(submitted_count=5),
        ):
            with self.assertRaises(RuntimeError) as caught:
                input_service.get_m5_02_input(make_settings(), DAY)
        self.assertIn("reports_json 条数与 submitted_count 不一致", str(caught.exception))

    def test_blocking_validation_error_propagates_without_report_response(self):
        cursor = FakeCursor(sample_rows())
        with fake_db(cursor), patch.object(
            input_service,
            "_build_daily_result",
            side_effect=ReportValidationError(4001, "时间戳倒挂"),
        ):
            with self.assertRaises(ReportValidationError) as caught:
                input_service.get_m5_02_input(make_settings(), DAY)
        self.assertEqual(caught.exception.code, 4001)
        self.assertEqual(cursor.executions, [])

    def test_invalid_date_is_business_error_before_database(self):
        cursor = FakeCursor(sample_rows())
        with fake_db(cursor):
            with self.assertRaises(ReportServiceError) as caught:
                input_service.get_m5_02_input(make_settings(), "2026-13-99")
        self.assertEqual(caught.exception.code, 4001)
        self.assertEqual(cursor.executions, [])


class InputRouterTests(unittest.TestCase):
    def test_router_success_envelope(self):
        fixture = {
            "date_range": "2026-11-02",
            "sql_stats": "{}",
            "reports_json": "[]",
            "unsubmitted_count": "11",
        }
        with patch.object(report_router, "get_m5_02_input", return_value=fixture) as func:
            response = report_router.m5_02_dify_input(report_date=DAY, settings=make_settings())
        func.assert_called_once()
        self.assertEqual(response["code"], 0)
        self.assertEqual(response["data"], fixture)

    def test_router_validation_error_is_http_200_code_4001(self):
        with patch.object(
            report_router,
            "get_m5_02_input",
            side_effect=ReportValidationError(4001, "时间戳倒挂"),
        ):
            response = report_router.m5_02_dify_input(report_date=DAY, settings=make_settings())
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.body)
        self.assertEqual(body["code"], 4001)
        self.assertEqual(body["message"], "时间戳倒挂")

    def test_router_unexpected_error_is_http_500_code_5000(self):
        with patch.object(
            report_router, "get_m5_02_input", side_effect=RuntimeError("boom")
        ), self.assertLogs("junjie.report.router", level="ERROR"):
            response = report_router.m5_02_dify_input(report_date=DAY, settings=make_settings())
        self.assertEqual(response.status_code, 500)
        body = json.loads(response.body)
        self.assertEqual(body["code"], 5000)


if __name__ == "__main__":
    unittest.main()
