"""Inspect or remove only throwaway M5-08 dashboards created by the browser acceptance script.

This local test tool reads the backend's normal connection settings and never creates or
modifies business data. It is not part of the application runtime.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pymysql


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend" / "junjie_service"))
from config import load_settings  # noqa: E402


def connect(settings):
    return pymysql.connect(
        host=settings.mysql_host,
        port=settings.mysql_port,
        user=settings.mysql_user,
        password=settings.mysql_password,
        database=settings.mysql_database,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
    )


def main() -> int:
    settings = load_settings()
    prefix = "E2E 验收看板%"
    with connect(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, schedule_name FROM report_schedule "
                "WHERE config_kind='dashboard' AND schedule_name LIKE %s ORDER BY id",
                (prefix,),
            )
            rows = cur.fetchall()
            if len(sys.argv) > 2 and sys.argv[1] == "delete":
                cur.execute(
                    "DELETE FROM report_schedule "
                    "WHERE config_kind='dashboard' AND schedule_name LIKE %s AND id=%s",
                    (prefix, int(sys.argv[2])),
                )
                print(json.dumps({"deleted": cur.rowcount, "id": int(sys.argv[2])}, ensure_ascii=False))
            else:
                cur.execute("SELECT COUNT(*) AS n FROM report_schedule WHERE config_kind='dashboard'")
                total = cur.fetchone()["n"]
                print(json.dumps({"e2eRows": rows, "dashboardTotal": total}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
