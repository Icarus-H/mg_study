"""Unit tests for M3-06 organization queries (no live database required)."""

from __future__ import annotations

import json
import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

from config import Settings, load_settings  # noqa: E402
from routers import org as org_router  # noqa: E402
from services import org_service  # noqa: E402
from services.org_service import OrgServiceError  # noqa: E402


def make_settings() -> Settings:
    return Settings(
        mysql_host="127.0.0.1",
        mysql_port=3306,
        mysql_database="education_service",
        mysql_user="root",
        mysql_password="",
    )


class FakeCursor:
    """Minimal DictCursor double returning one queued result per execute()."""

    def __init__(self, results: list[list[dict]] | None = None) -> None:
        self._results = list(results or [])
        self._current: list[dict] = []
        self.executions: list[tuple[str, object]] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.executions.append((sql, params))
        self._current = self._results.pop(0) if self._results else []
        return 1

    def fetchall(self):
        return self._current

    def fetchone(self):
        return self._current[0] if self._current else None


@contextmanager
def fake_db(cursor: FakeCursor):
    @contextmanager
    def _cursor_context(_settings):
        yield cursor

    with patch.object(org_service, "db_cursor", side_effect=_cursor_context):
        yield cursor


def dept_row(
    *,
    id: int = 2,
    org_name: str = "国际留学与市场销售部",
    parent_id: int | None = 1,
    parent_name: str | None = "粤教服务（广东教育国际交流服务中心）",
    org_level: int = 2,
    duty: str = "负责国际留学市场拓展。",
    manager_id: int | None = 2,
    manager_name: str | None = "张经理",
    sort_order: int = 2,
    member_count: int = 2,
) -> dict:
    return {
        "id": id,
        "org_name": org_name,
        "parent_id": parent_id,
        "parent_name": parent_name,
        "org_level": org_level,
        "duty": duty,
        "manager_id": manager_id,
        "manager_name": manager_name,
        "sort_order": sort_order,
        "member_count": member_count,
    }


def employee_row(
    *,
    user_id: int = 2,
    real_name: str = "张经理",
    department: str = "国际留学与市场销售部",
    contact_info: str | None = "13800000002",
    wecom_userid: str | None = "wecom_emp_02",
    position_name: str | None = "市场销售经理",
    job_duty: str | None = "负责国际留学市场销售团队管理。",
) -> dict:
    return {
        "user_id": user_id,
        "real_name": real_name,
        "department": department,
        "contact_info": contact_info,
        "wecom_userid": wecom_userid,
        "position_name": position_name,
        "job_duty": job_duty,
    }


class ConfigTests(unittest.TestCase):
    def test_load_settings_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = load_settings()
        self.assertEqual(settings.mysql_host, "127.0.0.1")
        self.assertEqual(settings.mysql_port, 3306)
        self.assertEqual(settings.mysql_database, "education_service")
        self.assertEqual(settings.mysql_user, "root")
        self.assertEqual(settings.mysql_password, "")

    def test_load_settings_overrides(self):
        env = {
            "MYSQL_HOST": "db.internal",
            "MYSQL_PORT": "3307",
            "MYSQL_DATABASE": "demo_org",
            "MYSQL_USER": "junjie",
            "MYSQL_PASSWORD": "secret-value",
        }
        with patch.dict(os.environ, env, clear=True):
            settings = load_settings()
        self.assertEqual(settings.mysql_host, "db.internal")
        self.assertEqual(settings.mysql_port, 3307)
        self.assertEqual(settings.mysql_database, "demo_org")
        self.assertEqual(settings.mysql_user, "junjie")
        self.assertEqual(settings.mysql_password, "secret-value")

    def test_invalid_port_falls_back(self):
        with patch.dict(os.environ, {"MYSQL_PORT": "not-a-port"}, clear=True):
            self.assertEqual(load_settings().mysql_port, 3306)


class MaskTests(unittest.TestCase):
    def test_masks_mobile_phone(self):
        self.assertEqual(org_service.mask_contact_info("13800000002"), "138****0002")
        self.assertEqual(org_service.mask_contact_info("+8613800000002"), "+86138****0002")

    def test_masks_email(self):
        self.assertEqual(
            org_service.mask_contact_info("zhang.li@example.com"),
            "z***@example.com",
        )

    def test_masks_mixed_work_contact(self):
        masked = org_service.mask_contact_info("13800000002 / zhang.li@example.com")
        self.assertEqual(masked, "138****0002 / z***@example.com")
        self.assertNotIn("13800000002", masked)
        self.assertNotIn("zhang.li@example.com", masked)

    def test_empty_and_none(self):
        self.assertIsNone(org_service.mask_contact_info(None))
        self.assertEqual(org_service.mask_contact_info(""), "")
        self.assertEqual(org_service.mask_contact_info("   "), "")


class TreeTests(unittest.TestCase):
    def test_build_tree_nests_children_in_input_order(self):
        rows = [
            dept_row(id=1, org_name="总部", parent_id=None, parent_name=None, org_level=1, sort_order=1, manager_id=1, manager_name="系统管理员", member_count=0),
            dept_row(id=2, org_name="市场部", parent_id=1, parent_name="总部", sort_order=2),
            dept_row(id=3, org_name="教务部", parent_id=1, parent_name="总部", sort_order=3),
            dept_row(id=4, org_name="项目组", parent_id=2, parent_name="市场部", sort_order=4),
        ]
        roots = org_service.build_org_tree(rows)
        self.assertEqual(len(roots), 1)
        root = roots[0]
        self.assertEqual(root["id"], 1)
        self.assertEqual([child["id"] for child in root["children"]], [2, 3])
        self.assertEqual([child["id"] for child in root["children"][0]["children"]], [4])
        self.assertEqual(root["children"][0]["manager_name"], "张经理")
        self.assertEqual(root["children"][0]["member_count"], 2)
        self.assertEqual(root["children"][0]["parent_name"], "总部")
        self.assertEqual(root["children"][0]["children"][0]["duty"], "负责国际留学市场拓展。")

    def test_orphan_parent_is_returned_as_root(self):
        rows = [
            dept_row(id=2, parent_id=99, parent_name=None),
            dept_row(id=3, parent_id=2, parent_name="国际留学与市场销售部"),
        ]
        roots = org_service.build_org_tree(rows)
        self.assertEqual([root["id"] for root in roots], [2])
        self.assertEqual([child["id"] for child in roots[0]["children"]], [3])

    def test_tree_query_is_sorted_and_active_only(self):
        rows = [dept_row(id=1, parent_id=None, parent_name=None, sort_order=1)]
        cursor = FakeCursor([rows])
        with fake_db(cursor):
            result = org_service.get_org_tree(make_settings())
        self.assertEqual([node["id"] for node in result], [1])
        sql, params = cursor.executions[0]
        self.assertIsNone(params)
        self.assertIn("WHERE o.status = 1", sql)
        self.assertIn("ORDER BY o.sort_order ASC, o.id ASC", sql)
        self.assertNotIn("SELECT *", sql.upper())


class SearchTests(unittest.TestCase):
    def test_blank_keyword_rejected_without_query(self):
        cursor = FakeCursor([])
        with fake_db(cursor):
            with self.assertRaises(OrgServiceError) as ctx:
                org_service.get_org_search(make_settings(), "   ")
        self.assertEqual(ctx.exception.code, 4001)
        self.assertEqual(cursor.executions, [])

    def test_search_escapes_wildcards_and_masks_contacts(self):
        departments = [dept_row(duty="负责招生咨询与校园渠道。")]
        employees = [
            employee_row(
                user_id=9,
                real_name="曹顾问",
                contact_info="13800000009 / cao.gu@example.com",
                position_name="留学招生顾问",
            )
        ]
        cursor = FakeCursor([departments, employees])
        with fake_db(cursor):
            result = org_service.get_org_search(make_settings(), "  招生%_  ")

        pattern = "%招生!%!_%"
        self.assertEqual(cursor.executions[0][1], (pattern, pattern))
        self.assertEqual(cursor.executions[1][1], (pattern, pattern, pattern, pattern))
        self.assertEqual(cursor.executions[0][0].count("%s"), 2)
        self.assertEqual(cursor.executions[1][0].count("%s"), 4)
        for sql, _ in cursor.executions:
            self.assertIn("ESCAPE '!'", sql)

        self.assertEqual(result["query"], "招生%_")
        self.assertEqual(result["department_total"], 1)
        self.assertEqual(result["employee_total"], 1)
        self.assertEqual(result["employees"][0]["contact_info"], "138****0009 / c***@example.com")
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("13800000009", dumped)
        self.assertNotIn("cao.gu@example.com", dumped)

    def test_search_query_whitelist_and_employee_filter(self):
        for sql in (org_service._DEPT_SEARCH_SQL, org_service._EMPLOYEE_SEARCH_SQL):
            self.assertNotIn("SELECT *", sql.upper())
            self.assertNotIn("password_hash", sql)
            self.assertNotIn("wechat_openid", sql)
            self.assertNotIn("avatar_url", sql)
        self.assertIn("u.user_type = 'employee'", org_service._EMPLOYEE_SEARCH_SQL)
        self.assertIn("u.status = 'normal'", org_service._EMPLOYEE_SEARCH_SQL)
        self.assertIn("o.status = 1", org_service._DEPT_SEARCH_SQL)


class DepartmentTests(unittest.TestCase):
    def test_detail_returns_department_members_with_masked_contacts(self):
        department = dept_row(id=2, org_name="国际留学与市场销售部", member_count=2)
        members = [
            employee_row(user_id=2, real_name="张经理", contact_info="13800000002"),
            employee_row(
                user_id=9,
                real_name="曹顾问",
                contact_info="13800000009",
                position_name="留学招生顾问",
            ),
        ]
        cursor = FakeCursor([[department], members])
        with fake_db(cursor):
            result = org_service.get_department_detail(make_settings(), 2)

        self.assertEqual(result["department"]["id"], 2)
        self.assertEqual(result["department"]["member_count"], 2)
        self.assertEqual(len(result["members"]), 2)
        self.assertEqual(result["members"][0]["position_name"], "市场销售经理")
        self.assertEqual(result["members"][0]["contact_info"], "138****0002")
        self.assertEqual(cursor.executions[0][1], (2,))
        self.assertEqual(cursor.executions[1][1], ("国际留学与市场销售部",))
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("13800000002", dumped)
        self.assertNotIn("13800000009", dumped)

    def test_detail_missing_or_disabled_department_returns_4001(self):
        cursor = FakeCursor([[]])
        with fake_db(cursor):
            with self.assertRaises(OrgServiceError) as ctx:
                org_service.get_department_detail(make_settings(), 999)
        self.assertEqual(ctx.exception.code, 4001)
        self.assertEqual(ctx.exception.message, "部门不存在或已停用")
        self.assertEqual(len(cursor.executions), 1)


class StatsTests(unittest.TestCase):
    def test_stats_returns_sql_counts(self):
        cursor = FakeCursor([[{"department_count": 15, "position_count": 8, "employee_count": 11}]])
        with fake_db(cursor):
            result = org_service.get_org_stats(make_settings())
        self.assertEqual(
            result,
            {"department_count": 15, "position_count": 8, "employee_count": 11},
        )
        sql, params = cursor.executions[0]
        self.assertIsNone(params)
        self.assertEqual(sql.count("COUNT(*)"), 3)
        self.assertIn("GROUP BY p.position_name", sql)
        self.assertIn("u.user_type = 'employee'", sql)
        self.assertIn("FROM sys_organization o", sql)
        self.assertNotIn("LIMIT", sql)

    def test_stats_defaults_zero_for_missing_counts(self):
        cursor = FakeCursor([[]])
        with fake_db(cursor):
            result = org_service.get_org_stats(make_settings())
        self.assertEqual(
            result,
            {"department_count": 0, "position_count": 0, "employee_count": 0},
        )


class StaticSqlSafetyTests(unittest.TestCase):
    def test_all_queries_are_select_only_and_use_whitelisted_columns(self):
        queries = (
            org_service._TREE_SQL,
            org_service._DEPT_SEARCH_SQL,
            org_service._DEPT_DETAIL_SQL,
            org_service._DEPT_MEMBERS_SQL,
            org_service._EMPLOYEE_SEARCH_SQL,
            org_service._STATS_SQL,
        )
        forbidden_words = ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "CREATE")
        forbidden_columns = (
            "password_hash",
            "username",
            "role_id",
            "wechat_openid",
            "avatar_url",
            "create_time",
            "update_time",
        )
        for sql in queries:
            upper = sql.upper()
            self.assertNotIn("SELECT *", upper)
            for word in forbidden_words:
                self.assertNotIn(word, upper)
            for column in forbidden_columns:
                self.assertNotIn(column, sql)
            self.assertNotIn("sys_user u WHERE u.user_type = 'student'", sql)

        self.assertNotIn("contact_info", org_service._TREE_SQL)
        self.assertNotIn("contact_info", org_service._DEPT_SEARCH_SQL)
        self.assertIn("u.contact_info", org_service._EMPLOYEE_SEARCH_SQL)
        self.assertIn("u.contact_info", org_service._DEPT_MEMBERS_SQL)
        self.assertIn("o.duty", org_service._DEPT_SELECT)
        self.assertIn("p.position_name", org_service._EMPLOYEE_SELECT)
        self.assertIn("p.job_duty", org_service._EMPLOYEE_SELECT)

    def test_only_active_employee_queries_touch_position_table_for_people(self):
        for sql in (org_service._DEPT_MEMBERS_SQL, org_service._EMPLOYEE_SEARCH_SQL):
            self.assertIn("u.user_type = 'employee'", sql)
            self.assertIn("u.status = 'normal'", sql)
        self.assertIn("u.user_type = 'employee'", org_service._STATS_SQL)
        self.assertIn("o.status = 1", org_service._TREE_SQL)


class RouterTests(unittest.TestCase):
    def test_blank_search_returns_unified_4001(self):
        response = org_router.org_search(q="   ", settings=make_settings())
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.body)
        self.assertEqual(body["code"], 4001)
        self.assertEqual(body["message"], "搜索关键词不能为空")

    def test_department_not_found_returns_unified_4001(self):
        sql_cursor = FakeCursor([[]])
        with fake_db(sql_cursor):
            response = org_router.org_department(department_id=999, settings=make_settings())
        self.assertEqual(response.status_code, 200)
        body = json.loads(response.body)
        self.assertEqual(body["code"], 4001)
        self.assertEqual(body["message"], "部门不存在或已停用")

    def test_unexpected_error_returns_5000_envelope(self):
        with patch.object(org_router, "get_org_tree", side_effect=RuntimeError("db error")), \
             patch.object(org_router.logger, "exception"):
            response = org_router.org_tree(settings=make_settings())
        self.assertEqual(response.status_code, 500)
        body = json.loads(response.body)
        self.assertEqual(body["code"], 5000)
        self.assertIn("失败", body["message"])

    def test_search_success_uses_ok_envelope(self):
        with patch.object(org_router, "get_org_search", return_value={"query": "张"}):
            response = org_router.org_search(q=" 张 ", settings=make_settings())
        self.assertIsInstance(response, dict)
        body = response
        self.assertEqual(body["code"], 0)
        self.assertEqual(body["data"], {"query": "张"})


if __name__ == "__main__":
    unittest.main()
