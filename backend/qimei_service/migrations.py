"""启动时自动迁移（只动齐镁自己的表和本服务新增的表）。

- 不修改 docs/db_init.sql 等公共文件；
- 若基础表缺失会给出导入指引；
- 自动创建本服务新增的 9 张表；
- 为 student_psych_alert 补充 is_false_positive 列（误报标记）。
"""
from __future__ import annotations

import logging

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from config import settings
from db import Base, engine
from models import NEW_TABLES

logger = logging.getLogger("qimei.migrations")

# 已有表需要补充的列（齐镁 Owner 表 + 本服务自建旧表），启动时自动 ALTER
EXTRA_COLUMNS: dict[str, dict[str, str]] = {
    "student_community_action": {"result": "VARCHAR(300)", "reviewed_by": "BIGINT", "reviewed_at": "DATETIME"},
    "student_chat_message": {"memory_excluded": "INT"},
    "student_chat_session": {"preferred_language": "VARCHAR(16)", "memory_after_id": "BIGINT"},
    "student_application_task": {"origin_key": "VARCHAR(80)"},
    "student_material": {"task_id": "BIGINT"},
    "student_email_digest": {"task_id": "BIGINT"},
    "student_custom_reminder": {"timezone": "VARCHAR(40) NOT NULL DEFAULT 'Asia/Shanghai'"},
    "student_offer": {'revision': 'INT NOT NULL DEFAULT 1'},
    "student_stage_deliverable": {'revision': 'INT NOT NULL DEFAULT 1'},
    "student_application_email": {'revision': 'INT NOT NULL DEFAULT 1'},
    "student_charge_item": {'revision': 'INT NOT NULL DEFAULT 1', 'currency': "VARCHAR(3) NOT NULL DEFAULT 'CNY'", 'decision': 'VARCHAR(16)', 'terms_version': 'INT NOT NULL DEFAULT 1'},
    "student_service_contract": {'revision': 'INT NOT NULL DEFAULT 1', 'currency': "VARCHAR(3) NOT NULL DEFAULT 'CNY'", 'decision': 'VARCHAR(16)'},
    "student_psych_alert": {
        "is_false_positive": "INT NOT NULL DEFAULT 0",
        "emotion_degree": "VARCHAR(16)",
        "handover_user_id": "BIGINT",
        "handover_role": "VARCHAR(32)",
        "handover_at": "DATETIME",
    },
    "academic_deadline": {
        "country": "VARCHAR(64)",
        "exam_name": "VARCHAR(128)",
    },
    "student_psych_profile": {
        "emotion_degree": "VARCHAR(16)",
        "last_morning_greeting_date": "DATE",
        "last_class_reminder_date": "DATE",
        "last_silence_recall_time": "DATETIME",
        "last_mood_check_date": "DATE",
    },
    "student_psych_record": {
        "emotion_degree": "VARCHAR(16)",
        "source": "VARCHAR(32)",
        "session_id": "BIGINT",
        "message_id": "BIGINT",
    },
    "student_notify_outbox": {
        "is_read": "INT NOT NULL DEFAULT 0",
        "read_at": "DATETIME",
    },
    "application_progress": {
        "sla_days": "INT NOT NULL DEFAULT 7",
        "country": "VARCHAR(64)",
        "degree": "VARCHAR(64)",
        "intake": "VARCHAR(64)",
        "application_no": "VARCHAR(128)",
        "portal_url": "VARCHAR(512)",
        "submitted_at": "DATETIME",
        "submitted_by": "BIGINT",
        "confirmation_email": "VARCHAR(255)",
        "app_status": "VARCHAR(16) NOT NULL DEFAULT 'active'",
        "notes": "TEXT",
        "priority": "VARCHAR(16) DEFAULT 'normal'",
    },
    "student_document": {
        "outline": "TEXT",
        "ai_generated": "INT NOT NULL DEFAULT 0",
        "ai_model": "VARCHAR(128)",
        "strategy_id": "BIGINT",
        "contributors": "JSON",
        "authenticity_confirmed": "INT NOT NULL DEFAULT 0",
        "authenticity_confirmed_by": "BIGINT",
        "authenticity_confirmed_at": "DATETIME",
    },
    "student_guardian_authorization": {
        "visible_scopes": "JSON",
    },
    "student_chat_session_summary": {
        "summary_json": "JSON",
        "curated_through_message_id": "BIGINT NOT NULL DEFAULT 0",
    },
    "student_memory": {
        "candidate_reason": "VARCHAR(200)",
        "confirmed_at": "DATETIME",
    },
    "student_ai_usage_log": {
        "context_chars": "INT NOT NULL DEFAULT 0",
        "context_tokens": "INT NOT NULL DEFAULT 0",
        "memory_count": "INT NOT NULL DEFAULT 0",
        "summary_chars": "INT NOT NULL DEFAULT 0",
        "prompt_cache_hit_tokens": "INT NOT NULL DEFAULT 0",
        "prompt_cache_miss_tokens": "INT NOT NULL DEFAULT 0",
    },
}

BASE_TABLES = [
    "sys_user",
    "sys_role",
    "student_info",
    "academic_deadline",
    "student_psych_profile",
    "student_psych_record",
    "student_psych_alert",
    "application_progress",
    "overseas_life_knowledge",
    "student_score",
    "course_project",
    "intent_config",
]


def ensure_database() -> None:
    """数据库不存在时自动创建（MySQL）。"""
    url = make_url(settings.db_url)
    if not url.drivername.startswith("mysql"):
        return
    if not url.database:
        return
    server_url = url.set(database=None)
    try:
        server_engine = create_engine(server_url, pool_pre_ping=True)
        with server_engine.connect() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{url.database}` "
                    "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            )
        server_engine.dispose()
    except OperationalError as exc:
        logger.warning("自动创建数据库失败（可手动创建）: %s", exc)


def run_migrations() -> None:
    ensure_database()
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    missing = [t for t in BASE_TABLES if t not in existing]
    if missing:
        raise RuntimeError(
            "基础表缺失: " + ", ".join(missing) + "；请先执行 docs/db_init.sql 与 docs/db_seed.sql 初始化数据库。"
        )

    # 1) 创建本服务新增的表（只创建不存在的）
    Base.metadata.create_all(bind=engine, tables=[m.__table__ for m in NEW_TABLES])
    logger.info("齐镁扩展表检查/创建完成")

    # 2) 给已有表补齐新增列（幂等）
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    is_sqlite = engine.dialect.name == "sqlite"
    for table, cols in EXTRA_COLUMNS.items():
        if table not in existing:
            continue
        current = {c["name"] for c in insp.get_columns(table)}
        for name, ddl in cols.items():
            if name in current:
                continue
            col_ddl = ddl
            if is_sqlite:
                col_ddl = col_ddl.replace("INT NOT NULL DEFAULT 0", "INTEGER NOT NULL DEFAULT 0")
                col_ddl = col_ddl.replace("DATETIME", "DATETIME")
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE `{table}` ADD COLUMN `{name}` {col_ddl}"))
            logger.info("已为 %s 补充列 %s", table, name)

    # 3) 初始化知识库/推送内容/政策/视频等默认数据（幂等，不覆盖已有数据）
    try:
        from services.seed_service import seed_all
        from db import SessionLocal

        with SessionLocal() as db:
            result = seed_all(db)
        logger.info("默认数据初始化: %s", result)
    except Exception:  # pragma: no cover - 种子数据失败不应阻塞服务启动
        logger.exception("初始化默认数据失败")
