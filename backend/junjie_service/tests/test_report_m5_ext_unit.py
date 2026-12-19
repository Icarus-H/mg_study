"""M5-08 注册表/看板与 M5-03/05/01/04 扩展取数的纯单元测试（不连接数据库）。"""

from __future__ import annotations

import re
import unittest
from datetime import date, datetime
from decimal import Decimal

from pydantic import ValidationError

from schemas.report_dashboard import DashboardConfig
from services.dashboard_service import (
    _require_admin,
    _require_view,
    _validated_config,
)
from services.report_inputs_ext import (
    _complaint_item,
    _lead_item,
    _mask_text,
    _pseudonym,
    _weekly_report_item,
    require_ext_input_access,
)
from services.report_permissions import Actor
from services.report_registry import (
    REGISTRY,
    REGISTRY_SCHEMA_VERSION,
    REPORT_TYPES,
    MetricSpec,
    context_public,
    evaluate_with_cursor,
    get_metric,
    list_metrics,
    metric_keys_for_type,
    period_context,
)
from services.report_service import ReportServiceError


class FakeCursor:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows or []
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


def actor(**overrides) -> Actor:
    data = dict(
        id=1, real_name="管理员", user_type="admin", role_code="admin",
        role_status=1, department="总经办", status="normal",
    )
    data.update(overrides)
    return Actor(**data)


class RegistryTests(unittest.TestCase):
    def test_schema_version_and_metric_counts(self):
        self.assertEqual(REGISTRY_SCHEMA_VERSION, "junjie.m5-08.metrics.v1")
        self.assertEqual(
            {key: len(metric_keys_for_type(key)) for key in REPORT_TYPES},
            {"customer_ops": 12, "weekly_summary": 10, "complaint_weekly": 13, "psych_weekly": 10},
        )
        self.assertEqual(len(REGISTRY), 45)
        self.assertEqual(len(list_metrics()), 45)
        self.assertEqual(len(list_metrics("weekly_summary")), 10)

    def test_every_sql_template_is_static_select_with_registered_params(self):
        forbidden = re.compile(
            r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE|CALL|LOAD|HANDLER)\b",
            re.IGNORECASE,
        )
        for spec in REGISTRY.values():
            with self.subTest(metric=spec.metric_key):
                self.assertIsInstance(spec, MetricSpec)
                self.assertTrue(spec.sql_template.upper().lstrip().startswith("SELECT"))
                self.assertNotIn(";", spec.sql_template)
                self.assertNotIn("--", spec.sql_template)
                self.assertIsNone(forbidden.search(spec.sql_template))
                named = set(re.findall(r"%\((\w+)\)s", spec.sql_template))
                self.assertEqual(named, set(spec.params))
                self.assertNotIn("%s", spec.sql_template)
                # 没有字面百分号残留，避免 PyMySQL 把 % 当格式符。
                self.assertNotIn("%", re.sub(r"%\((\w+)\)s", "", spec.sql_template))

    def test_public_metric_metadata_shape_and_unregistered_rejection(self):
        for spec in REGISTRY.values():
            data = spec.public()
            self.assertEqual(data["metric_key"], spec.metric_key)
            self.assertTrue(data["label"])
            self.assertTrue(data["formula"])
            self.assertTrue(data["source_tables"])
            self.assertIn("sql_template", data)
        with self.assertRaises(ReportServiceError) as ctx:
            get_metric("not_registered_metric")
        self.assertEqual(ctx.exception.code, 4001)

    def test_list_metrics_unknown_type_rejected(self):
        with self.assertRaises(ReportServiceError):
            list_metrics("daily_summary")

    def test_period_context_natural_week_boundaries_and_previous(self):
        for day in ("2026-11-02", "2026-11-08", "2026-12-31"):
            ctx = period_context("weekly_summary", day)
            self.assertEqual(ctx["start_date"].weekday(), 0)
            self.assertEqual((ctx["end_date"] - ctx["start_date"]).days, 6)
            self.assertEqual((ctx["start_date"] - ctx["prev_start_date"]).days, 7)
            self.assertEqual(ctx["prev_end_date"], ctx["start_date"] - __import__("datetime").timedelta(days=1))
            self.assertEqual(ctx["end_at"] - ctx["start_at"], __import__("datetime").timedelta(days=7))
            self.assertLess(ctx["end_at"], datetime(2027, 1, 11))
        self.assertEqual(period_context("weekly_summary", "2026-11-08")["start_date"], date(2026, 11, 2))
        self.assertEqual(period_context("weekly_summary", "2026-11-08")["end_date"], date(2026, 11, 8))

    def test_period_context_natural_month_including_year_wrap(self):
        ctx = period_context("customer_ops", "2026-12-18")
        self.assertEqual(ctx["start_date"], date(2026, 12, 1))
        self.assertEqual(ctx["end_date"], date(2026, 12, 31))
        self.assertEqual(ctx["prev_start_date"], date(2026, 11, 1))
        self.assertEqual(ctx["prev_end_date"], date(2026, 11, 30))
        jan = period_context("customer_ops", "2027-01-05")
        self.assertEqual(jan["start_date"], date(2027, 1, 1))
        self.assertEqual(jan["prev_start_date"], date(2026, 12, 1))
        self.assertEqual(jan["prev_end_date"], date(2026, 12, 31))
        self.assertEqual(jan["window_type"], "natural_month")

    def test_context_public_serializes_dates_and_comparison(self):
        data = context_public(period_context("complaint_weekly", "2026-11-29"))
        self.assertEqual(data["report_date"], "2026-11-29")
        self.assertEqual(data["start_date"], "2026-11-23")
        self.assertEqual(data["end_date"], "2026-11-29")
        self.assertEqual(data["start_at"], "2026-11-23 00:00:00")
        self.assertEqual(data["comparison"]["start_at"], "2026-11-16 00:00:00")

    def test_scalar_and_median_execution_use_named_context(self):
        cur = FakeCursor(row={"value": Decimal("12.50")})
        result = evaluate_with_cursor(cur, "complaint_weekly", "2026-11-29", ["complaint_satisfaction_avg"])
        item = result["metrics"][0]
        self.assertEqual(item["value"], 12.5)
        self.assertEqual(item["unit"], "分")
        self.assertEqual(result["report_type"], "complaint_weekly")
        self.assertEqual(item["params"], ["start_at", "end_at"])
        self.assertIsInstance(cur.executed[0][1]["start_at"], datetime)
        cur2 = FakeCursor(rows=[{"value": Decimal("1.0")}, {"value": Decimal("3.0")}])
        result2 = evaluate_with_cursor(cur2, "complaint_weekly", "2026-11-29", "complaint_median_resolution_hours")
        self.assertEqual(result2["metrics"][0]["value"], 2.0)
        self.assertEqual(result2["metrics"][0]["value_mode"], "median")

    def test_mismatched_metric_type_and_blank_keys_rejected(self):
        with self.assertRaises(ReportServiceError):
            evaluate_with_cursor(FakeCursor(), "weekly_summary", "2026-11-08", ["customer_total_leads"])
        with self.assertRaises(ReportServiceError):
            evaluate_with_cursor(FakeCursor(), "weekly_summary", "2026-11-08", " , ")
        with self.assertRaises(ReportServiceError):
            evaluate_with_cursor(FakeCursor(), "daily_summary", "2026-11-08", None)


class InputSafetyTests(unittest.TestCase):
    def test_access_roles_for_extended_inputs(self):
        admin = actor()
        manager = actor(id=2, real_name="张经理", user_type="employee", role_code="manager", department="国际留学与市场销售部")
        psych_leader = actor(id=12, real_name="杨老师", user_type="employee", role_code="team_leader", department="学生心理关怀中心")
        teaching_leader = actor(id=3, real_name="林班主任", user_type="employee", role_code="team_leader", department="教务与学生服务部")
        for report_type in ("weekly_summary", "complaint_weekly", "customer_ops", "psych_weekly"):
            require_ext_input_access(admin, report_type)
        for report_type in ("weekly_summary", "complaint_weekly", "customer_ops"):
            require_ext_input_access(manager, report_type)
        with self.assertRaises(ReportServiceError):
            require_ext_input_access(manager, "psych_weekly")
        require_ext_input_access(psych_leader, "psych_weekly")
        with self.assertRaises(ReportServiceError):
            require_ext_input_access(teaching_leader, "weekly_summary")
        with self.assertRaises(ReportServiceError):
            require_ext_input_access(actor(role_code="employee", user_type="employee"), "weekly_summary")

    def test_mask_text_removes_phone_email_and_truncates(self):
        text = _mask_text("请联系 13812345678 或 zhang@example.com；" + "长" * 30, 20)
        self.assertNotIn("13812345678", text)
        self.assertNotIn("zhang@example.com", text)
        self.assertLessEqual(len(text), 21)

    def test_pseudonym_is_salted_and_deterministic_for_one_salt(self):
        a = _pseudonym(987654321, "salt-a")
        self.assertEqual(a, _pseudonym(987654321, "salt-a"))
        self.assertNotEqual(a, _pseudonym(987654322, "salt-a"))
        self.assertNotEqual(a, _pseudonym(987654321, "salt-b"))
        self.assertTrue(a.startswith("匿名-"))
        self.assertNotIn("987654321", a)

    def test_weekly_item_masks_contacts_filters_placeholders_and_drops_internal_ids(self):
        row = {
            "report_id": 99, "employee_id": 2, "employee_name": "张经理", "department": "市场部",
            "report_date": date(2026, 11, 3), "submitted_at": datetime(2026, 11, 4, 9, 22),
            "content": "电话 13812345678 联系", "key_progress": ["完成 a@b.com 沟通"],
            "risks": ["无重大风险", " N/A ", "材料待补充"],
            "next_plan": "跟进 13900001111",
        }
        item = _weekly_report_item(row)
        self.assertNotIn("report_id", item)
        self.assertNotIn("employee_id", item)
        self.assertTrue(item["is_supplement"])
        self.assertEqual(item["risks"], ["材料待补充"])
        self.assertNotIn("13812345678", item["completed_today"])
        self.assertNotIn("a@b.com", item["completed_today"])
        self.assertIn("a***@b.com", item["completed_today"])
        self.assertNotIn("13900001111", item["tomorrow_plan"])
        self.assertEqual(item["report_date"], "2026-11-03")

    def test_complaint_item_anonymized_and_strict_overdue_threshold(self):
        base = {
            "ticket_id": 7, "student_id": 987654321, "category": "课程安排", "title": "反馈", "content": "内容",
            "detail": "细节", "status": "pending", "priority": "high", "satisfaction": None,
            "solution": "", "create_time": datetime(2026, 11, 20, 0, 0),
            "update_time": datetime(2026, 11, 20, 1, 0),
        }
        exactly = dict(base, age_hours_at_period_end=Decimal("72.0"))
        overdue = dict(base, age_hours_at_period_end=Decimal("72.1"))
        item = _complaint_item(exactly, {"start_date": date(2026, 11, 16)}, "salt")
        self.assertFalse(item["is_overdue_at_period_end"])
        self.assertTrue(_complaint_item(overdue, {}, "salt")["is_overdue_at_period_end"])
        self.assertNotIn("student_id", item)
        self.assertNotIn("987654321", item["student_ref"])

    def test_lead_item_strips_customer_identity_and_masks_contact_like_text(self):
        row = {
            "id": 14, "status": "signed", "source_channel": "转介绍", "intended_country": "德国",
            "intended_major": "电子电器", "education_level": "本科", "background_info": "电话13812345678",
            "lost_reason": "", "remark": "mail a@b.com", "create_time": datetime(2026, 11, 3, 18, 0),
            "update_time": datetime(2026, 11, 4, 18, 0), "last_contact_time": None,
        }
        item = _lead_item(dict(row, customer_name="不应出现", contact_info="13812345678"))
        self.assertNotIn("customer_name", item)
        self.assertNotIn("contact_info", item)
        self.assertNotIn("13812345678", item["background_info"])
        self.assertNotIn("a@b.com", item["remark"])


class DashboardSchemaTests(unittest.TestCase):
    def payload(self):
        return {
            "title": "周报看板", "report_type": "weekly_summary",
            "widgets": [
                {"widget_id": "due", "title": "应交", "metric_key": "weekly_due_count"},
                {"widget_id": "rate", "title": "提交率", "metric_key": "weekly_submission_rate", "chart_type": "line"},
            ],
            "refresh_interval_seconds": 120,
        }

    def test_valid_dashboard_normalized_and_adds_schema_version(self):
        config = _validated_config(DashboardConfig.model_validate(self.payload()))
        self.assertEqual(config["schema_version"], "junjie.m5-08.dashboard.v1")
        self.assertEqual([w["metric_key"] for w in config["widgets"]], ["weekly_due_count", "weekly_submission_rate"])
        self.assertEqual(config["filters"], ["report_date"])
        self.assertEqual(config["refresh_interval_seconds"], 120)

    def test_duplicate_widget_id_or_metric_rejected(self):
        p = self.payload()
        p["widgets"][1]["widget_id"] = "due"
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)
        p = self.payload()
        p["widgets"][1]["metric_key"] = "weekly_due_count"
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)

    def test_unknown_metric_mismatched_type_and_extra_fields_rejected(self):
        p = self.payload()
        p["widgets"][0]["metric_key"] = "made_up_metric"
        with self.assertRaises(ReportServiceError):
            _validated_config(DashboardConfig.model_validate(p))
        p = self.payload()
        p["widgets"][0]["metric_key"] = "customer_total_leads"
        with self.assertRaises(ReportServiceError):
            _validated_config(DashboardConfig.model_validate(p))
        p = self.payload()
        p["unexpected"] = 1
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)
        p = self.payload()
        p["widgets"][0]["chart_type"] = "scatter3d"
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)

    def test_refresh_filter_widgets_bounds(self):
        p = self.payload()
        p["refresh_interval_seconds"] = -1
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)
        p = self.payload()
        p["refresh_interval_seconds"] = 86401
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)
        p = self.payload()
        p["filters"] = ["department"]
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)
        p = self.payload()
        p["widgets"] = []
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)
        p = self.payload()
        p["widgets"] = [
            {"widget_id": f"w{i}", "title": "重复模板", "metric_key": "weekly_due_count"}
            for i in range(25)
        ]
        with self.assertRaises(ValidationError):
            DashboardConfig.model_validate(p)

    def test_dashboard_management_and_view_permissions(self):
        admin = actor()
        manager = actor(id=2, real_name="张经理", user_type="employee", role_code="manager", department="市场部")
        leader = actor(id=12, real_name="杨老师", user_type="employee", role_code="team_leader", department="学生心理关怀中心")
        _require_admin(admin)
        with self.assertRaises(ReportServiceError):
            _require_admin(manager)
        _require_view(manager, "weekly_summary")
        with self.assertRaises(ReportServiceError):
            _require_view(manager, "psych_weekly")
        with self.assertRaises(ReportServiceError):
            _require_view(leader, "psych_weekly")


if __name__ == "__main__":
    unittest.main()
