"""Small PyMySQL connection helper for junjie_service."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import pymysql
from pymysql.cursors import DictCursor

from config import Settings


def connect(settings: Settings) -> pymysql.connections.Connection:
    return pymysql.connect(
        host=settings.mysql_host,
        port=settings.mysql_port,
        user=settings.mysql_user,
        password=settings.mysql_password,
        database=settings.mysql_database,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=5,
        read_timeout=30,
        write_timeout=30,
    )


@contextmanager
def db_cursor(settings: Settings) -> Iterator[DictCursor]:
    conn = connect(settings)
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ping_database(settings: Settings) -> bool:
    try:
        with db_cursor(settings) as cur:
            cur.execute("SELECT 1 AS ok")
            return cur.fetchone() is not None
    except Exception:
        return False
