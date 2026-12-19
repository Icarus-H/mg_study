"""本服务涉及的数据库表（与 docs/db_init.sql 保持一致，仅定义需要的列）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Enum,
    Integer,
    JSON,
    LargeBinary,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase

MYSQL_TABLE_ARGS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class Base(DeclarativeBase):
    pass


class KnowledgeBase(Base):
    __tablename__ = "knowledge_base"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    category = Column(String(32), nullable=False)
    title = Column(String(255), nullable=False)
    content = Column(Text, nullable=False)
    source_file = Column(String(512), nullable=True)
    chunk_index = Column(Integer, nullable=False, default=0)
    embedding_vector = Column(LargeBinary, nullable=True)
    status = Column(Integer, nullable=False, default=1)
    create_time = Column(DateTime, nullable=False, server_default=func.now())
    update_time = Column(DateTime, nullable=False, server_default=func.now())


class IntentConfig(Base):
    __tablename__ = "intent_config"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    intent_code = Column(String(64), nullable=False)
    intent_name = Column(String(128), nullable=False)
    scene = Column(String(32), nullable=False)
    system_prompt = Column(Text, nullable=True)
    routing_rule = Column(JSON, nullable=True)
    status = Column(Integer, nullable=False, default=1)
    create_time = Column(DateTime, nullable=False, server_default=func.now())
    update_time = Column(DateTime, nullable=False, server_default=func.now())


class CourseProject(Base):
    __tablename__ = "course_project"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    project_name = Column(String(255), nullable=False)
    category = Column(String(64), nullable=True)
    description = Column(Text, nullable=True)
    target_audience = Column(String(255), nullable=True)
    price = Column(Numeric(10, 2), nullable=True)
    duration = Column(String(64), nullable=True)
    tags = Column(JSON, nullable=True)
    status = Column(Integer, nullable=False, default=1)
    create_time = Column(DateTime, nullable=False, server_default=func.now())
    update_time = Column(DateTime, nullable=False, server_default=func.now())


class EventLecture(Base):
    __tablename__ = "event_lecture"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    event_name = Column(String(255), nullable=False)
    event_type = Column(String(16), nullable=False)
    description = Column(Text, nullable=True)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=True)
    location = Column(String(255), nullable=True)
    max_participants = Column(Integer, nullable=True)
    current_participants = Column(Integer, nullable=False, default=0)
    organizer_id = Column(BigInteger, nullable=True)
    status = Column(String(16), nullable=False, default="upcoming")
    create_time = Column(DateTime, nullable=False, server_default=func.now())
    update_time = Column(DateTime, nullable=False, server_default=func.now())


class EventRegistration(Base):
    __tablename__ = "event_registration"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    event_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=True)
    customer_name = Column(String(64), nullable=True)
    contact_info = Column(String(128), nullable=True)
    status = Column(String(16), nullable=False, default="registered")
    remark = Column(String(255), nullable=True)
    # 注意：当前库中该表没有 update_time 列，这里故意不映射，插入时由数据库默认值补即可。
    create_time = Column(DateTime, nullable=False, server_default=func.now())


class ChatSession(Base):
    __tablename__ = "chat_session"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    session_id = Column(String(64), nullable=False, unique=True)
    user_id = Column(BigInteger, nullable=True)
    visitor_name = Column(String(64), nullable=True)
    visitor_contact = Column(String(128), nullable=True)
    status = Column(String(16), nullable=False, default="active")
    last_message_time = Column(DateTime, nullable=True)
    create_time = Column(DateTime, nullable=False, server_default=func.now())
    close_time = Column(DateTime, nullable=True)


class LvqingChatSessionChannel(Base):
    __tablename__ = "lvqing_chat_session_channel"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    session_id = Column(String(64), nullable=False, unique=True)
    source_channel = Column(String(32), nullable=False)
    last_channel = Column(String(32), nullable=False)
    create_time = Column(DateTime, nullable=False, server_default=func.now())
    update_time = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class ChatMessage(Base):
    __tablename__ = "chat_message"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    session_id = Column(String(64), nullable=False)
    role = Column(String(16), nullable=False)
    content = Column(Text, nullable=False)
    intent_code = Column(String(64), nullable=True)
    tokens_used = Column(Integer, nullable=True)
    response_time_ms = Column(Integer, nullable=True)
    create_time = Column(DateTime, nullable=False, server_default=func.now())


class LlmModelConfig(Base):
    __tablename__ = "llm_model_config"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    model_code = Column(String(64), nullable=False, unique=True)
    provider = Column(String(64), nullable=False)
    role_type = Column(String(16), nullable=False, default="primary")
    priority = Column(Integer, nullable=False, default=10)
    endpoint_url = Column(String(255), nullable=True)
    fail_count = Column(Integer, nullable=False, default=0)
    status = Column(Integer, nullable=False, default=1)
    create_time = Column(DateTime, nullable=False, server_default=func.now())
    update_time = Column(DateTime, nullable=False, server_default=func.now())


__all__ = [
    "Base",
    "KnowledgeBase",
    "IntentConfig",
    "CourseProject",
    "EventLecture",
    "EventRegistration",
    "ChatSession",
    "LvqingChatSessionChannel",
    "ChatMessage",
    "LlmModelConfig",
    "datetime",
]
