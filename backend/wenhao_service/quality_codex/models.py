from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from ..models import Base, now


class Chat(Base):
    __tablename__ = "chat_session"
    id = Column(Integer, primary_key=True)
    session_id = Column(String(64), unique=True, nullable=False)
    user_id = Column(BigInteger)
    visitor_name = Column(String(64))
    status = Column(String(16), default="active")
    last_message_time = Column(DateTime, default=now)
    create_time = Column(DateTime, default=now)
    close_time = Column(DateTime)


class Message(Base):
    __tablename__ = "chat_message"
    id = Column(Integer, primary_key=True)
    session_id = Column(String(64), index=True, nullable=False)
    role = Column(String(16), nullable=False)
    content = Column(Text, nullable=False)
    intent_code = Column(String(64))
    tokens_used = Column(Integer)
    response_time_ms = Column(Integer)
    create_time = Column(DateTime, default=now)


class Case(Base):
    """Only sessions registered here belong to M2-12's retention policy."""

    __tablename__ = "wh_quality_session"
    session_id = Column(String(64), primary_key=True)
    channel = Column(String(16), nullable=False)
    guest_hash = Column(String(64))
    stars = Column(Integer)
    resolved = Column(String(16))
    feedback = Column(Text)
    sampled = Column(Integer, default=0, nullable=False)
    human = Column(Integer, default=0)
    risk = Column(String(16))
    reasons = Column(JSON, nullable=False, default=list)
    stage = Column(String(20), default="none", index=True)
    owner = Column(BigInteger)
    todo_id = Column(BigInteger)
    version = Column(Integer, default=0, nullable=False)


class Evidence(Base):
    __tablename__ = "wh_quality_evidence"
    __table_args__ = (UniqueConstraint("session_id", "event_id"),)
    message_id = Column(BigInteger, primary_key=True, autoincrement=False)
    session_id = Column(String(64), index=True, nullable=False)
    event_id = Column(String(64), nullable=False)
    source = Column(String(16))
    citation = Column(String(255))
    agent_id = Column(BigInteger)
    audit_id = Column(BigInteger)
    risk = Column(String(16))
    reason = Column(String(80))
    blocked = Column(Integer, default=0)


class Annotation(Base):
    __tablename__ = "wh_quality_annotation"
    id = Column(Integer, primary_key=True)
    session_id = Column(String(64), index=True, nullable=False)
    message_id = Column(BigInteger)
    operator_id = Column(BigInteger, nullable=False)
    action = Column(String(32), nullable=False)
    category = Column(String(48))
    note = Column(Text)
    create_time = Column(DateTime, default=now)
