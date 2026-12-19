"""Use existing team tables unchanged. Only the wh_* tables are installed by this service."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import JSON, BigInteger, Column, DateTime, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase

CST = timezone(timedelta(hours=8))


def now():
    return datetime.now(CST).replace(tzinfo=None, microsecond=0)


class Base(DeclarativeBase):
    pass


class Todo(Base):
    __tablename__ = "todo_item"
    id = Column(Integer, primary_key=True)
    assignee_id = Column(BigInteger)
    todo_type = Column(String(32))
    title = Column(String(255))
    description = Column(Text)
    related_type = Column(String(64))
    related_id = Column(BigInteger)
    priority = Column(String(16))
    status = Column(String(16), default="pending")
    due_time = Column(DateTime)
    completed_time = Column(DateTime)
    create_time = Column(DateTime, default=now)
    update_time = Column(DateTime, default=now, onupdate=now)


class Log(Base):
    __tablename__ = "notification_log"
    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger)
    notification_type = Column(String(64))
    related_type = Column(String(64))
    related_id = Column(BigInteger)
    title = Column(String(255))
    content = Column(Text)
    target_url = Column(String(512))
    channel = Column(String(16))
    status = Column(String(16), default="pending")
    retry_count = Column(Integer, default=0)
    next_retry_time = Column(DateTime)
    send_time = Column(DateTime)
    error_message = Column(Text)
    create_time = Column(DateTime, default=now)


class TaskInfo(Base):
    __tablename__ = "wh_task_info"
    todo_id = Column(BigInteger, primary_key=True, autoincrement=False)
    business_key = Column(String(64), nullable=False, unique=True)
    kind = Column(String(32), nullable=False, index=True)
    target_url = Column(String(512))
    last_reminder = Column(DateTime)
    daily_count = Column(Integer, nullable=False, default=0)


class History(Base):
    __tablename__ = "wh_task_history"
    id = Column(Integer, primary_key=True)
    todo_id = Column(BigInteger, index=True)
    assignee_id = Column(BigInteger)
    action = Column(String(32))
    event_time = Column(DateTime, default=now)
    log_ids = Column(JSON)


class Delivery(Base):
    __tablename__ = "wh_delivery"
    log_id = Column(BigInteger, primary_key=True, autoincrement=False)
    event_key = Column(String(64), nullable=False, unique=True)
    fingerprint = Column(String(64), nullable=False)
    read_time = Column(DateTime)
    todo_ids = Column(JSON)
    urgent = Column(Integer, default=0)
    simulated = Column(Integer, default=0)
    last_attempt = Column(DateTime)


class Setting(Base):
    __tablename__ = "wh_setting"
    name = Column(String(96), primary_key=True)
    value = Column(JSON, nullable=False)
    updated_by = Column(BigInteger, nullable=False)
    updated_at = Column(DateTime, default=now, onupdate=now)
