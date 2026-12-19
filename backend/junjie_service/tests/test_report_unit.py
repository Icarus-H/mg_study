"""Unit tests for M5-07 report data foundation (no live database required)."""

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

from pydantic import ValidationError  # noqa: E402

from config import Settings  # noqa: E402
from schemas.report import DailySummaryRequest  # noqa: E402
from services import report_service  # noqa: E402
from services.report_service import (  # noqa: E402
    ALERT_METRIC_KEYS,
    DRILLDOWN_SQL,
    METRIC_KEYS,
    METRIC_META,
    ReportServiceError,
    ReportValidationError,
)

DAY = date(2026, 11, 2)
PREVIOUS_DAY = date(2026, 11, 1)


def make_settings() -> Settings:
    return Settings(
        mysql_host="127.0.0.1",
        mysql_port=3306,
        mysql_database="education_service",
        mysql_user="root",
        mysql_password="",
    )


class FakeCursor:
    """SQL-keyed DictCursor double: returns queued rows for exact SQL constants."""

    def __init__(self, handler) -> None:
        self.handler = handler
        self.executions: list[tuple[str, object]] = []
        self.lastrowid = 0
        self._rows: list[dict] = []

    def execute(self, sql, params=None):
        self.executions.append((sql, params))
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


@contextmanager
def fake_db(handler):
    cursor = FakeCursor(handler)

    @contextmanager
    def _cursor_context(_settings):
        yield cursor

    with patch.object(report_service, "db_cursor", side_effect=_cursor_context):
        yield cursor


def daily_handler(
    *,
    current_rows: int = 4,
    previous_rows: int = 4,
    missing_rows: list[dict] | None = None,
    inversion_rows: list[dict] | None = None,
    extra=None,
):
    """Build a handler for a valid two-day period plus optional INSERT/SELECT hooks."""

    def handler(sql, params, cursor):
        if sql == report_service.PERIOD_ROW_COUNT_SQL:
            if params == (DAY,):
                return [{"value": current_rows}]
            if params == (PREVIOUS_DAY,):
                return [{"value": previous_rows}]
            raise AssertionError(f"unexpected period params: {params!r}")
        if sql == report_service.MISSING_ROWS_SQL:
            return missing_rows if params == (DAY,) else []
        if sql == report_service.INVERSION_ROWS_SQL:
            return inversion_rows if params == (DAY,) else []
        if sql == report_service.DUE_COUNT_SQL:
            return [{"value": 11}]
        if sql == report_service.SUBMITTED_COUNT_SQL:
            return [{"value": 5 if params == (DAY,) else 4}]
        if sql == report_service.UNSUBMITTED_COUNT_SQL:
            return [{"value": 6 if params == (DAY,) else 7}]
        if sql == report_service.SUPPLEMENT_COUNT_SQL:
            return [{"value": 5 if params == (DAY,) else 4}]
        if sql == report_service.RISK_COUNT_SQL:
            return [{"value": 2}]
        if sql == report_service.UNSUBMITTED_LIST_SQL:
            if params == (DAY,):
                return [
                    {
                        "user_id": 2,
                        "real_name": "张经理",
                        "department": "国际留学与市场销售部",
                        "organization_id": 2,
                        "org_name": "国际留学与市场销售部",
                    }
                ]
            return []
        if extra is not None:
            return extra(sql, params, cursor)
        raise AssertionError(f"unexpected SQL in test: {sql[:60]!r}")

    return handler


class MetricContractTests(unittest.TestCase):
    def test_metric_keys_metadata_and_builder_contract(self):
        self.assertEqual(
            METRIC_KEYS,
            (
                "due_count",
                "submitted_count",
                "unsubmitted_count",
                "supplement_count",
                "submission_rate",
                "risk_count",
                "unsubmitted_list",
            ),
        )
        self.assertEqual(set(METRIC_META), set(METRIC_KEYS))
        for key in METRIC_KEYS:
            self.assertTrue(METRIC_META[key]["formula"])
            self.assertTrue(METRIC_META[key]["source_table"])
            self.assertTrue(METRIC_META[key]["unit"])

        values = {
            "due_count": 11,
            "submitted_count": 5,
            "unsubmitted_count": 6,
            "supplement_count": 5,
            "submission_rate": 45.45,
            "risk_count": 2,
        }
        rows = [
            {
                "user_id": 2,
                "real_name": "张经理",
                "department": "国际留学与市场销售部",
                "organization_id": 2,
                "org_name": "国际留学与市场销售部",
            }
        ]
        metrics = report_service._build_metrics(values, rows, DAY)
        self.assertEqual(len(metrics), 7)
        expected_keys = {
            "metric_key",
            "value",
            "unit",
            "formula",
            "source_table",
            "time_range",
            "drilldown_query",
        }
        for metric in metrics:
            self.assertEqual(set(metric), expected_keys)
            self.assertEqual(metric["time_range"], {"start": "2026-11-02", "end": "2026-11-02"})
            self.assertIn(
                f"/api/junjie/report/drilldown?metric_key={metric['metric_key']}",
                metric["drilldown_query"],
            )
            self.assertIn("report_date=2026-11-02", metric["drilldown_query"])
            self.assertTrue(metric["formula"])
            self.assertTrue(metric["source_table"])
        self.assertEqual(metrics[4]["unit"], "%")
        self.assertEqual(metrics[4]["value"], 45.45)
        self.assertEqual(metrics[-1]["value"], rows)

    def test_alert_metric_keys_exclude_list_metric(self):
        self.assertEqual(set(ALERT_METRIC_KEYS), set(METRIC_KEYS) - {"unsubmitted_list"})


class ParsingTests(unittest.TestCase):
    def test_coerce_day_accepts_iso_date_datetime_and_string(self):
        self.assertEqual(report_service._coerce_day(DAY), DAY)
        self.assertEqual(report_service._coerce_day(datetime(2026, 11, 2, 13, 5)), DAY)
        self.assertEqual(report_service._coerce_day(" 2026-11-02 "), DAY)

    def test_coerce_day_rejects_bad_values(self):
        for value in ("2026/11/02", "2026-02-30", "", None, 20261102):
            with self.subTest(value=value):
                with self.assertRaises(ReportServiceError) as ctx:
                    report_service._coerce_day(value)
                self.assertEqual(ctx.exception.code, 4001)

    def test_json_safe_handles_database_types_without_losing_nested_values(self):
        value = {
            "whole": Decimal("11.0"),
            "fraction": Decimal("45.45"),
            "date": date(2026, 11, 2),
            "datetime": datetime(2026, 11, 2, 3, 4, 5),
            "items": [Decimal("2"), {"x": date(2026, 12, 18)}],
        }
        self.assertEqual(
            report_service._json_safe(value),
            {
                "whole": 11,
                "fraction": 45.45,
                "date": "2026-11-02",
                "datetime": "2026-11-02 03:04:05",
                "items": [2, {"x": "2026-12-18"}],
            },
        )

    def test_parse_json_cell_is_tolerant(self):
        self.assertEqual(report_service._parse_json_cell('{"a": 1}'), {"a": 1})
        self.assertEqual(report_service._parse_json_cell({"a": 1}), {"a": 1})
        self.assertEqual(report_service._parse_json_cell("not-json"), "not-json")


class ValidationTests(unittest.TestCase):
    def test_validate_period_zero_rows_is_not_an_error(self):
        cursor = FakeCursor(
            lambda sql, params, cur: [{"value": 0}]
            if sql == report_service.PERIOD_ROW_COUNT_SQL
            else []
        )
        check = report_service._validate_period(cursor, DAY)
        self.assertEqual(check, {"report_date": "2026-11-02", "row_count": 0, "errors": []})

    def test_validate_period_blocks_missing_fields_and_non_array_risks(self):
        row = {
            "id": 40,
            "employee_id": 13,
            "report_date": DAY,
            "status": "submitted",
            "create_time": None,
            "update_time": datetime(2026, 11, 2, 3, 30),
            "risks_missing": 1,
        }

        def handler(sql, params, cursor):
            if sql == report_service.PERIOD_ROW_COUNT_SQL:
                return [{"value": 1}]
            if sql == report_service.MISSING_ROWS_SQL:
                return [row]
            if sql == report_service.INVERSION_ROWS_SQL:
                return []
            raise AssertionError("unexpected SQL")

        check = report_service._validate_period(FakeCursor(handler), DAY)
        self.assertEqual(len(check["errors"]), 1)
        error = check["errors"][0]
        self.assertEqual(error["code"], "MISSING_REQUIRED_VALUES")
        self.assertEqual(error["row_count"], 1)
        self.assertEqual(error["rows"][0]["id"], 40)
        self.assertEqual(error["rows"][0]["missing_fields"], ["create_time", "risks"])
        self.assertNotIn("raw_content", json.dumps(error, ensure_ascii=False, default=str))

    def test_validate_period_blocks_both_timestamp_inversions(self):
        row = {
            "id": 40,
            "employee_id": 13,
            "report_date": DAY,
            "create_time": datetime(2026, 11, 1, 3, 0),
            "update_time": datetime(2026, 11, 1, 3, 30),
            "create_before_report_date": 1,
            "update_before_create": 1,
        }

        def handler(sql, params, cursor):
            if sql == report_service.PERIOD_ROW_COUNT_SQL:
                return [{"value": 1}]
            if sql == report_service.MISSING_ROWS_SQL:
                return []
            if sql == report_service.INVERSION_ROWS_SQL:
                return [row]
            raise AssertionError("unexpected SQL")

        check = report_service._validate_period(FakeCursor(handler), DAY)
        error = check["errors"][0]
        self.assertEqual(error["code"], "TIMESTAMP_INVERSION")
        self.assertEqual(
            error["rows"][0]["issues"],
            ["create_time_before_report_date", "update_time_before_create_time"],
        )

    def test_missing_fields_does_not_treat_empty_risks_array_as_missing(self):
        row = {
            "employee_id": 2,
            "report_date": DAY,
            "status": "submitted",
            "create_time": datetime(2026, 11, 2, 3, 0),
            "update_time": datetime(2026, 11, 2, 3, 30),
            "risks_missing": 0,
            "risks": [],
        }
        self.assertEqual(report_service._missing_fields(row), [])

    def test_validation_payload_statuses(self):
        ok_check = {"row_count": 4, "errors": []}
        self.assertEqual(
            report_service._validation_payload(ok_check, ok_check, [], [])["status"], "ok"
        )
        self.assertEqual(
            report_service._validation_payload(ok_check, ok_check, [{"code": "W"}], [])["status"],
            "warning",
        )
        self.assertEqual(
            report_service._validation_payload(ok_check, ok_check, [], [{"metric_key": "x"}])[
                "status"
            ],
            "warning",
        )
        self.assertEqual(
            report_service._validation_payload(
                {"row_count": 1, "errors": [{"code": "E"}]}, None, [], []
            )["status"],
            "blocked",
        )


class AlertTests(unittest.TestCase):
    def _alerts(self, current, previous):
        return report_service._calculate_alerts(
            {"risk_count": current}, {"risk_count": previous}
        )

    def test_upward_change_strictly_greater_than_threshold_alerts(self):
        self.assertEqual(self._alerts(400, 100), [])
        alerts = self._alerts(401, 100)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["direction"], "up")
        self.assertEqual(alerts[0]["change_percent"], 301.0)
        self.assertEqual(alerts[0]["metric_key"], "risk_count")
        self.assertEqual(alerts[0]["threshold_percent"], 300.0)

    def test_upward_change_at_threshold_does_not_alert(self):
        self.assertEqual(self._alerts(400, 100), [])

    def test_zero_baseline_growth_alerts_without_a_finite_percentage(self):
        alerts = self._alerts(5, 0)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["direction"], "up")
        self.assertIsNone(alerts[0]["change_percent"])
        self.assertEqual(alerts[0]["previous"], 0)
        self.assertEqual(alerts[0]["current"], 5)
        self.assertEqual(self._alerts(0, 0), [])

    def test_downward_collapse_more_than_threshold_alerts(self):
        alerts = self._alerts(100, 401)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["direction"], "down")
        self.assertEqual(alerts[0]["drop_percent"], 301.0)
        self.assertEqual(alerts[0]["change_percent"], -75.06)
        self.assertEqual(self._alerts(100, 400), [])

    def test_drop_to_zero_always_alerts_as_extreme_drop(self):
        alerts = self._alerts(0, 5)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["direction"], "down")
        self.assertEqual(alerts[0]["change_percent"], -100.0)
        self.assertIsNone(alerts[0]["drop_percent"])

    def test_small_changes_and_unchanged_values_do_not_alert(self):
        self.assertEqual(self._alerts(5, 4), [])
        self.assertEqual(self._alerts(4, 5), [])
        self.assertEqual(self._alerts(5, 5), [])


class DailyResultTests(unittest.TestCase):
    def test_build_daily_result_returns_all_metrics_and_validation(self):
        cursor = FakeCursor(daily_handler())
        result = report_service._build_daily_result(cursor, DAY)
        self.assertEqual(result["report_date"], "2026-11-02")
        self.assertEqual(result["previous_date"], "2026-11-01")
        self.assertEqual(len(result["metrics"]), 7)
        by_key = {m["metric_key"]: m for m in result["metrics"]}
        self.assertEqual(by_key["due_count"]["value"], 11)
        self.assertEqual(by_key["submitted_count"]["value"], 5)
        self.assertEqual(by_key["unsubmitted_count"]["value"], 6)
        self.assertEqual(by_key["supplement_count"]["value"], 5)
        self.assertEqual(by_key["submission_rate"]["value"], 45.45)
        self.assertEqual(by_key["risk_count"]["value"], 2)
        self.assertEqual(len(by_key["unsubmitted_list"]["value"]), 1)
        self.assertEqual(result["validation"]["status"], "ok")
        self.assertEqual(result["validation"]["row_counts"], {"current": 4, "previous": 4})
        self.assertEqual(result["validation"]["alerts"], [])
        self.assertEqual(result["validation"]["warnings"], [])
        # Only read queries are issued by the metric computation.
        for sql, params in cursor.executions:
            self.assertTrue(sql.lstrip().startswith("SELECT"))
            self.assertTrue(params is None or isinstance(params, tuple))
            if params is not None:
                self.assertTrue(all(isinstance(value, date) for value in params))

    def test_empty_day_returns_zero_metrics_and_warning(self):
        def handler(sql, params, cursor):
            if sql == report_service.PERIOD_ROW_COUNT_SQL:
                if params != (DAY,):
                    raise AssertionError("empty day must not query previous-period validation")
                return [{"value": 0}]
            if sql == report_service.MISSING_ROWS_SQL or sql == report_service.INVERSION_ROWS_SQL:
                raise AssertionError("empty day should return before row checks")
            if sql == report_service.DUE_COUNT_SQL:
                return [{"value": 11}]
            if sql == report_service.UNSUBMITTED_COUNT_SQL:
                return [{"value": 11}]
            if sql in (
                report_service.SUBMITTED_COUNT_SQL,
                report_service.SUPPLEMENT_COUNT_SQL,
                report_service.RISK_COUNT_SQL,
            ):
                return [{"value": 0}]
            if sql == report_service.UNSUBMITTED_LIST_SQL:
                return [{"user_id": 2, "real_name": "张经理"}]
            raise AssertionError(f"unexpected SQL {sql[:60]!r}")

        result = report_service._build_daily_result(FakeCursor(handler), DAY)
        by_key = {m["metric_key"]: m["value"] for m in result["metrics"]}
        self.assertEqual(
            by_key,
            {
                "due_count": 11,
                "submitted_count": 0,
                "unsubmitted_count": 11,
                "supplement_count": 0,
                "submission_rate": 0.0,
                "risk_count": 0,
                "unsubmitted_list": [{"user_id": 2, "real_name": "张经理"}],
            },
        )
        self.assertEqual(result["validation"]["status"], "warning")
        self.assertEqual(result["validation"]["row_counts"], {"current": 0, "previous": None})
        self.assertEqual(result["validation"]["warnings"][0]["code"], "EMPTY_DAILY_REPORT")

    def test_blocked_period_raises_before_metric_queries(self):
        bad_row = {
            "id": 40,
            "employee_id": 13,
            "report_date": DAY,
            "create_before_report_date": 1,
            "update_before_create": 0,
        }
        handler = daily_handler(inversion_rows=[bad_row])
        cursor = FakeCursor(handler)
        with self.assertRaises(ReportValidationError) as ctx:
            report_service._build_daily_result(cursor, DAY)
        self.assertEqual(ctx.exception.code, 4001)
        self.assertEqual(ctx.exception.data["validation"]["status"], "blocked")
        self.assertEqual(ctx.exception.data["validation"]["errors"][0]["code"], "TIMESTAMP_INVERSION")
        executed = [sql for sql, _ in cursor.executions]
        self.assertNotIn(report_service.DUE_COUNT_SQL, executed)
        self.assertNotIn(report_service.INSERT_SNAPSHOT_SQL, executed)

    def test_invalid_baseline_warns_and_skips_comparison(self):
        baseline_bad = [{"id": 8, "employee_id": 2, "create_before_report_date": 0, "update_before_create": 1}]

        def handler(sql, params, cursor):
            if sql == report_service.INVERSION_ROWS_SQL and params == (PREVIOUS_DAY,):
                return baseline_bad
            return daily_handler()(sql, params, cursor)

        result = report_service._build_daily_result(FakeCursor(handler), DAY)
        codes = [w["code"] for w in result["validation"]["warnings"]]
        self.assertEqual(codes, ["BASELINE_INVALID"])
        self.assertEqual(result["validation"]["alerts"], [])


class DrilldownTests(unittest.TestCase):
    def test_unknown_metric_key_is_rejected_from_whitelist(self):
        with self.assertRaises(ReportServiceError) as ctx:
            report_service.get_drilldown(make_settings(), "drop_table", "2026-11-02")
        self.assertEqual(ctx.exception.code, 4001)
        self.assertEqual(ctx.exception.data["metric_key"], "drop_table")
        self.assertEqual(set(ctx.exception.data["allowed"]), set(DRILLDOWN_SQL))

    def test_drilldown_uses_whitelisted_readonly_sql_for_selected_metric(self):
        def handler(sql, params, cursor):
            if sql == report_service.PERIOD_ROW_COUNT_SQL:
                return [{"value": 14}]
            if sql == report_service.MISSING_ROWS_SQL or sql == report_service.INVERSION_ROWS_SQL:
                return []
            if sql == report_service.RISK_DRILLDOWN_SQL:
                return [
                    {
                        "report_id": 8,
                        "employee_id": 9,
                        "real_name": "曹顾问",
                        "department": "国际留学与市场销售部",
                        "report_date": DAY,
                        "status": "submitted",
                        "risk_item": "材料待补充",
                        "create_time": datetime(2026, 11, 11, 3, 0),
                        "update_time": datetime(2026, 11, 11, 3, 30),
                    }
                ]
            raise AssertionError("unexpected SQL for drilldown")

        with fake_db(handler) as cursor:
            result = report_service.get_drilldown(make_settings(), "risk_count", DAY)
        self.assertEqual(result["metric_key"], "risk_count")
        self.assertEqual(result["report_date"], "2026-11-02")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["risk_item"], "材料待补充")
        self.assertEqual(result["validation"]["status"], "ok")
        self.assertEqual(result["validation"]["row_count"], 14)
        for sql, params in cursor.executions:
            self.assertTrue(sql.lstrip().startswith("SELECT"))
        self.assertIn((report_service.RISK_DRILLDOWN_SQL, (DAY,)), cursor.executions)

    def test_due_count_drilldown_does_not_bind_unused_date_parameter(self):
        def handler(sql, params, cursor):
            if sql == report_service.PERIOD_ROW_COUNT_SQL:
                return [{"value": 14}]
            if sql == report_service.MISSING_ROWS_SQL or sql == report_service.INVERSION_ROWS_SQL:
                return []
            if sql == report_service.DUE_DRILLDOWN_SQL:
                return [{"user_id": 2, "real_name": "张经理", "department": "国际留学与市场销售部"}]
            raise AssertionError("unexpected SQL for due_count drilldown")

        with fake_db(handler) as cursor:
            result = report_service.get_drilldown(make_settings(), "due_count", DAY)
        self.assertEqual(result["metric_key"], "due_count")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["user_id"], 2)
        self.assertIn((report_service.DUE_DRILLDOWN_SQL, None), cursor.executions)


class SnapshotTests(unittest.TestCase):
    def _snapshot_row(self, report_id: int = 77) -> dict:
        return {
            "id": report_id,
            "report_type": "daily_summary",
            "report_title": "员工日报汇总（2026-11-02）",
            "report_content": json.dumps({"metrics": {"due_count": 11}}, ensure_ascii=False),
            "period_start": DAY,
            "period_end": DAY,
            "generated_by": 8,
            "status": "completed",
            "error_message": None,
            "sql_stats": json.dumps({"schema_version": "junjie.m5-07.v1", "metrics": []}),
            "create_time": datetime(2026, 12, 18, 20, 40, 42),
        }

    def test_generate_daily_summary_inserts_report_and_sql_stats_snapshot(self):
        inserts: list[tuple] = []

        def extra(sql, params, cursor):
            if sql == report_service.INSERT_SNAPSHOT_SQL:
                inserts.append(params)
                cursor.lastrowid = 77
                return []
            if sql == report_service.SELECT_SNAPSHOT_SQL:
                self.assertEqual(params, (77, "daily_summary"))
                return [self._snapshot_row()]
            raise AssertionError(f"unexpected extra SQL {sql[:60]!r}")

        handler = daily_handler(extra=extra)
        with fake_db(handler) as cursor:
            result = report_service.generate_daily_summary(
                make_settings(), "2026-11-02", generated_by=8
            )
        self.assertEqual(len(inserts), 1)
        report_type, title, content_json, period_start, period_end, generated_by, stats_json = inserts[0]
        self.assertEqual(report_type, "daily_summary")
        self.assertEqual(title, "员工日报汇总（2026-11-02）")
        self.assertEqual((period_start, period_end), (DAY, DAY))
        self.assertEqual(generated_by, 8)
        content = json.loads(content_json)
        self.assertEqual(content["report_type"], "daily_summary")
        self.assertEqual(content["report_date"], "2026-11-02")
        self.assertEqual(content["metrics"]["due_count"], 11)
        self.assertEqual(content["validation_status"], "ok")
        snapshot = json.loads(stats_json)
        self.assertEqual(snapshot["schema_version"], "junjie.m5-07.v1")
        self.assertEqual(snapshot["report_date"], "2026-11-02")
        self.assertEqual(snapshot["previous_date"], "2026-11-01")
        self.assertEqual(len(snapshot["metrics"]), 7)
        self.assertEqual(snapshot["validation"]["status"], "ok")
        self.assertRegex(snapshot["generated_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(result["report_id"], 77)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["generated_at"], snapshot["generated_at"])
        self.assertEqual(result["created_at"], "2026-12-18 20:40:42")
        self.assertEqual(result["sql_stats"], snapshot)
        self.assertEqual(len(result["metrics"]), 7)
        # The only statement that writes is the single snapshot INSERT into own table.
        write_sql = [sql for sql, _ in cursor.executions if not sql.lstrip().startswith("SELECT")]
        self.assertEqual(write_sql, [report_service.INSERT_SNAPSHOT_SQL])
        self.assertIn("INSERT INTO report_generation", report_service.INSERT_SNAPSHOT_SQL)
        self.assertIn("sql_stats", report_service.INSERT_SNAPSHOT_SQL)

    def test_generate_daily_summary_blocks_without_insert_on_validation_error(self):
        bad_row = {"id": 40, "employee_id": 13, "report_date": DAY, "risks_missing": 1}
        handler = daily_handler(missing_rows=[bad_row])
        with fake_db(handler) as cursor:
            with self.assertRaises(ReportValidationError):
                report_service.generate_daily_summary(make_settings(), DAY, generated_by=8)
        executed = [sql for sql, _ in cursor.executions]
        self.assertNotIn(report_service.INSERT_SNAPSHOT_SQL, executed)

    def test_get_daily_summary_parses_json_cells_and_enforces_report_type(self):
        calls: list[tuple] = []

        def handler(sql, params, cursor):
            calls.append((sql, params))
            if sql == report_service.SELECT_SNAPSHOT_SQL:
                return [self._snapshot_row(31)]
            raise AssertionError("unexpected SQL")

        with fake_db(handler):
            result = report_service.get_daily_summary(make_settings(), 31)
        self.assertEqual(result["id"], 31)
        self.assertEqual(result["report_content"], {"metrics": {"due_count": 11}})
        self.assertEqual(result["sql_stats"]["schema_version"], "junjie.m5-07.v1")
        self.assertEqual(calls, [(report_service.SELECT_SNAPSHOT_SQL, (31, "daily_summary"))])

    def test_get_daily_summary_rejects_unknown_id(self):
        with fake_db(lambda sql, params, cursor: []):
            with self.assertRaises(ReportServiceError) as ctx:
                report_service.get_daily_summary(make_settings(), 999)
        self.assertEqual(ctx.exception.code, 4001)
        self.assertIn("不存在", ctx.exception.message)


class RequestAndStaticTests(unittest.TestCase):
    def test_daily_summary_request_defaults_and_validation(self):
        req = DailySummaryRequest(report_date="2026-11-02")
        self.assertEqual(req.report_date, DAY)
        self.assertIsNone(req.generated_by)
        req2 = DailySummaryRequest(report_date=DAY, generated_by=8)
        self.assertEqual(req2.generated_by, 8)
        for payload in (
            {"report_date": "2026-11-02", "generated_by": 0},
            {"report_date": "2026-11-02", "extra_field": "x"},
            {"report_date": "not-a-date"},
            {"generated_by": 8},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    DailySummaryRequest(**payload)

    def test_metric_and_drilldown_sql_are_readonly_whitelist_constants(self):
        metric_sql = [
            report_service.PERIOD_ROW_COUNT_SQL,
            report_service.MISSING_ROWS_SQL,
            report_service.INVERSION_ROWS_SQL,
            report_service.DUE_COUNT_SQL,
            report_service.SUBMITTED_COUNT_SQL,
            report_service.UNSUBMITTED_COUNT_SQL,
            report_service.SUPPLEMENT_COUNT_SQL,
            report_service.RISK_COUNT_SQL,
            report_service.UNSUBMITTED_LIST_SQL,
        ]
        for sql in metric_sql + list(DRILLDOWN_SQL.values()):
            self.assertTrue(sql.lstrip().startswith("SELECT"))
            self.assertNotIn("SELECT *", sql.upper())
            self.assertNotIn("raw_content", sql.lower())
        for key, sql in DRILLDOWN_SQL.items():
            self.assertIn(key, METRIC_KEYS)
            self.assertTrue(sql.lstrip().startswith("SELECT"))
        self.assertTrue(report_service.INSERT_SNAPSHOT_SQL.lstrip().startswith("INSERT INTO report_generation"))
        self.assertTrue(report_service.SELECT_SNAPSHOT_SQL.lstrip().startswith("SELECT"))
        self.assertNotIn("raw_content", report_service.SELECT_SNAPSHOT_SQL.lower())


if __name__ == "__main__":
    unittest.main()
