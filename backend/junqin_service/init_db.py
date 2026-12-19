"""本地演示初始化。默认只在空库执行建表基线，已有团队库仅应用增量。"""

import argparse
import re

from pymysql.constants import CLIENT

from app.core.config import BASE, settings
from app.core.db import connect
from app.core.security import hash_password, matches

DEMO_USERS = (
    "admin",
    "manager_zhang",
    "teacher_lin",
    "sales_chen",
    "stu_zhangmingyu",
    "stu_lixinyi",
    "stu_wanghaoyu",
)


def run_script(db, script):
    # mysql 客户端的 DELIMITER 不是服务端 SQL。保持过程体内的分号原样。
    for block in re.split(r"(?m)^DELIMITER [^\n]+\n|\$\$$", script):
        if block.strip():
            db.execute(block.strip())
            while db.nextset():
                pass


def set_demo_passwords(db):
    if not settings.demo_password:
        return
    db.execute(
        "SELECT id, password_hash FROM sys_user WHERE username IN %s",
        (DEMO_USERS,),
    )
    for row in db.fetchall():
        if not matches(settings.demo_password, row["password_hash"]):
            db.execute(
                "UPDATE sys_user SET password_hash=%s WHERE id=%s",
                (hash_password(settings.demo_password), row["id"]),
            )


def initialize(*, rebuild=False):
    name = settings.db_name
    if not re.fullmatch(r"[a-zA-Z0-9_]+", name):
        raise ValueError("数据库名称不合法")
    if rebuild and (
        name != "education_service"
        or settings.db_host not in ("127.0.0.1", "localhost", "::1")
    ):
        raise ValueError("仅允许重建本机 education_service 库")

    # 两份公共 SQL 都包含 USE，测试时必须指向本次独立库。
    docs = BASE.parents[1] / "docs"
    base, seed = (
        (docs / filename)
        .read_text(encoding="utf-8-sig")
        .replace("`education_service`", f"`{name}`")
        for filename in ("db_init.sql", "db_seed.sql")
    )
    tables = set(re.findall(r"CREATE TABLE `(\w+)`", base))
    with (
        connect(database=False, client_flag=CLIENT.MULTI_STATEMENTS) as conn,
        conn.cursor() as db,
    ):
        if rebuild:
            db.execute(f"DROP DATABASE IF EXISTS `{name}`")
        db.execute(
            "SELECT table_name AS name FROM information_schema.tables WHERE table_schema=%s",
            (name,),
        )
        existing = {r["name"] for r in db.fetchall()}
        if not existing:
            run_script(db, base)
        elif not tables.issubset(existing):
            raise ValueError(
                "团队基线不完整，请先备份，确认后使用 --rebuild 重建本地演示库"
            )
        else:
            db.execute(f"USE `{name}`")

        db.execute("SELECT 1 FROM sys_user LIMIT 1")
        if not db.fetchone():
            run_script(db, seed)
            conn.commit()
        for filename in ("01_junqin_patch.sql", "02_junqin_seed.sql"):
            run_script(db, (BASE / "sql" / filename).read_text(encoding="utf-8"))
        set_demo_passwords(db)
        conn.commit()
        return len(tables - existing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="清空并重建本机 education_service 库，执行前请备份",
    )
    args = parser.parse_args()
    print(f"新增基础表 {initialize(rebuild=args.rebuild)} 张，补丁及演示种子已应用。")
