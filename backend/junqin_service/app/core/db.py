from contextlib import contextmanager

import pymysql
from pymysql.cursors import DictCursor

from app.core.config import settings


def connect(database=True, **kwargs):
    return pymysql.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password,
        database=settings.db_name if database else None,
        charset="utf8mb4",
        cursorclass=DictCursor,
        connect_timeout=4,
        init_command="SET time_zone='+08:00', SESSION transaction_isolation='READ-COMMITTED'",
        **kwargs,
    )


@contextmanager
def transaction():
    conn = connect()
    try:
        with conn.cursor() as db:
            yield db
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_db():
    with transaction() as db:
        yield db
