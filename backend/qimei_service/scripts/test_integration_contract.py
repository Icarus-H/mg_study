"""联调入口和离线建库契约。无需启动服务或连接数据库。"""
import re
import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import _cors_origins, settings
from main import API_PREFIX, app
from migrations import EXTRA_COLUMNS, NEW_TABLES


class GatewayTest(unittest.TestCase):
    def setUp(self):
        # 不进入 lifespan，避免自动迁移和定时任务。
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_health(self):
        for prefix in ("", API_PREFIX):
            with self.subTest(prefix=prefix):
                response = self.client.get(prefix + "/health")
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertIs(type(body["code"]), int)
                self.assertEqual(body["code"], 0)
                self.assertEqual(body["message"], "ok")
                self.assertEqual(body["data"]["status"], "ok")
                self.assertEqual(body["data"]["service"], settings.service_name)
                if not prefix:
                    self.assertEqual(body["data"]["api_prefix"], API_PREFIX)

    def preflight(self, origin):
        return self.client.options("/health", headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Session-Token",
        })

    def test_origin_configuration(self):
        self.assertEqual(
            _cors_origins(" https://example.org/, http://localhost:5173 "),
            ["https://example.org", "http://localhost:5173"],
        )
        for invalid in ("*", "https://*.example.org", "https://example.org,*", "null"):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                _cors_origins(invalid)

    def test_allowed_origins(self):
        for origin in settings.cors_origins:
            with self.subTest(origin=origin):
                response = self.preflight(origin)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers.get("access-control-allow-origin"), origin)
                self.assertNotEqual(origin, "*")

    def test_foreign_origin(self):
        response = self.preflight("https://localhost.other.invalid")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("access-control-allow-origin", response.headers)


class SchemaTest(unittest.TestCase):
    def test_offline_schema_covers_service(self):
        sql_dir = ROOT.parents[1] / "sql"
        sql = "\n".join(
            (sql_dir / name).read_text(encoding="utf-8")
            for name in ("base_sql", "qimei_ddl.sql")
        )
        tables = {}
        for table, body in re.findall(
            r"CREATE TABLE IF NOT EXISTS `(\w+)`\s*\((.*?)\)\s*ENGINE", sql, re.I | re.S
        ):
            tables[table] = set(re.findall(r"^\s*`(\w+)`", body, re.M))
        for table, body in re.findall(r"ALTER TABLE `(\w+)`([^;]+);", sql, re.I):
            tables[table].update(re.findall(r"ADD COLUMN `(\w+)`", body, re.I))
        for model in NEW_TABLES:
            table = model.__tablename__
            with self.subTest(table=table):
                self.assertIn(table, tables.keys())
                self.assertFalse(set(model.__table__.columns.keys()) - tables[table])
        for table, columns in EXTRA_COLUMNS.items():
            with self.subTest(extension=table):
                self.assertFalse(set(columns) - tables[table])


if __name__ == "__main__":
    unittest.main()
