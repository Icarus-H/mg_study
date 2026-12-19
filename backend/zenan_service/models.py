"""zenan_service 涉及的数据库表（与 sql/base_sql、sql/zenan_ddl.sql 保持一致，仅定义需要的列）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase

MYSQL_TABLE_ARGS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}
BigIntPK = BigInteger().with_variant(Integer, "sqlite")
BigInt = BigInteger().with_variant(Integer, "sqlite")


class Base(DeclarativeBase):
    pass


class SysUser(Base):
    """系统用户表 sys_user 的最小映射（用于线索分配时校验跟进人）。"""

    __tablename__ = "sys_user"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    username = Column(String(64), nullable=True)
    password_hash = Column(String(255), nullable=True)
    real_name = Column(String(64), nullable=True)
    user_type = Column(String(16), nullable=False)
    role_id = Column(BigInt, nullable=True)
    department = Column(String(64), nullable=True)
    contact_info = Column(String(128), nullable=True)
    wechat_openid = Column(String(64), nullable=True)
    wecom_userid = Column(String(64), nullable=True)
    avatar_url = Column(String(255), nullable=True)
    status = Column(String(16), nullable=False, default="normal")
    create_time = Column(DateTime, nullable=True, server_default=func.now())
    update_time = Column(DateTime, nullable=True, server_default=func.now())


class CrmLead(Base):
    """意向客户表 crm_lead 映射（Owner: zenan，完整 DDL 见 sql/base_sql）。"""

    __tablename__ = "crm_lead"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    customer_name = Column(String(64), nullable=False)
    contact_info = Column(String(128), nullable=True)
    gender = Column(String(8), nullable=True)
    age = Column(Integer, nullable=True)
    education_level = Column(String(64), nullable=True)
    intended_country = Column(String(128), nullable=True)
    intended_major = Column(String(128), nullable=True)
    background_info = Column(Text, nullable=True)
    status = Column(String(16), nullable=False, default="new")
    customer_profile_id = Column(BigInt, nullable=True)
    source_channel = Column(String(64), nullable=True)
    owner_employee_id = Column(BigInt, nullable=False)
    last_contact_time = Column(DateTime, nullable=True)
    lost_reason = Column(String(255), nullable=True)
    remark = Column(Text, nullable=True)
    merged_into_id = Column(BigInt, nullable=True)
    is_merged = Column(Integer, nullable=False, default=0)
    create_time = Column(DateTime, nullable=True, server_default=func.now())
    update_time = Column(DateTime, nullable=True, server_default=func.now())


class CrmFollowUp(Base):
    """客户跟进记录表 crm_follow_up（Owner: zenan）。"""

    __tablename__ = "crm_follow_up"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    lead_id = Column(BigInt, nullable=False)
    employee_id = Column(BigInt, nullable=False)
    follow_type = Column(String(16), nullable=True)
    content = Column(Text, nullable=False)
    next_plan = Column(String(255), nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class WriteOperationLog(Base):
    """写操作日志表：一次预览对应一行，记录预案、确认与审计结论。"""

    __tablename__ = "write_operation_log"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    request_id = Column(String(64), nullable=False, unique=True, index=True)
    operation_kind = Column(String(16), nullable=False, default="normal")  # normal | compensate
    compensate_of_request_id = Column(String(64), nullable=True)
    action_id = Column(String(64), nullable=False)
    module_name = Column(String(64), nullable=False)
    title = Column(String(128), nullable=True)
    summary = Column(String(512), nullable=True)
    conversation_id = Column(String(64), nullable=False)
    turn_id = Column(String(64), nullable=False)
    confirm_turn_id = Column(String(64), nullable=True)
    operator_id = Column(BigInt, nullable=False)
    operator_role = Column(String(16), nullable=False)
    primary_model = Column(String(64), nullable=False)
    action_type = Column(String(16), nullable=False)
    target_table = Column(String(64), nullable=False)
    target_id = Column(String(64), nullable=True)
    target_label = Column(String(255), nullable=True)
    before_json = Column(JSON, nullable=True)
    after_json = Column(JSON, nullable=True)
    changes_json = Column(JSON, nullable=True)
    params_json = Column(JSON, nullable=True)
    warnings_json = Column(JSON, nullable=True)
    risk_level = Column(String(16), nullable=False)
    requires_reason = Column(Boolean, nullable=False, default=False)
    reversible = Column(Boolean, nullable=False, default=False)
    reason = Column(String(512), nullable=True)
    user_message = Column(Text, nullable=True)
    user_confirmation = Column(Text, nullable=True)
    plan_hash = Column(String(64), nullable=False)
    status = Column(String(24), nullable=False, default="pending_confirm")
    compensated_by_request_id = Column(String(64), nullable=True)
    confirm_token_hash = Column(String(64), nullable=True)
    confirm_expire_at = Column(DateTime, nullable=True)
    confirmed_by = Column(BigInt, nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    audit_status = Column(String(16), nullable=True)
    audit_model = Column(String(64), nullable=True)
    audit_reason = Column(Text, nullable=True)
    audit_risk_level = Column(String(16), nullable=True)
    audit_violations = Column(JSON, nullable=True)
    audit_log_id = Column(BigInt, nullable=True)
    audit_json = Column(JSON, nullable=True)
    result_json = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class WriteOperationEvent(Base):
    """写操作事件表：proposed / confirmed / audit_* / executed / failed / ... 只追加。"""

    __tablename__ = "write_operation_event"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    operation_id = Column(BigInt, nullable=False, index=True)
    request_id = Column(String(64), nullable=False, index=True)
    event_type = Column(String(24), nullable=False)
    operator_id = Column(BigInt, nullable=True)
    detail_json = Column(JSON, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class AiAuditLog(Base):
    """操作审计与 AI 日志表 ai_audit_log（完整 DDL 见 sql/base_sql / docs/db_init.sql）。"""

    __tablename__ = "ai_audit_log"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    module_name = Column(String(64), nullable=False)
    operator_id = Column(BigInt, nullable=True)
    action_type = Column(String(32), nullable=False)
    target_table = Column(String(64), nullable=True)
    target_id = Column(BigInt, nullable=True)
    primary_model = Column(String(64), nullable=True)
    audit_model = Column(String(64), nullable=True)
    audit_status = Column(String(16), nullable=False, default="pending")
    audit_reason = Column(Text, nullable=True)
    manual_override = Column(Boolean, nullable=False, default=False)
    payload_snapshot = Column(JSON, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class ProfileRule(Base):
    """客户画像判定规则表 profile_rule（Owner: zenan，完整 DDL 见 sql/base_sql）。"""

    __tablename__ = "profile_rule"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    product_line = Column(String(128), nullable=False)
    rule_name = Column(String(128), nullable=False)
    rule_content = Column(JSON, nullable=True)
    match_prompt = Column(Text, nullable=True)
    priority = Column(Integer, nullable=False, default=0)
    status = Column(Integer, nullable=False, default=1)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class CustomerSource(Base):
    """客户信息来源表 customer_source（Owner: zenan，完整 DDL 见 docs/db_init.sql）。"""

    __tablename__ = "customer_source"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    source_type = Column(String(16), nullable=False, default="text")
    raw_content = Column(Text, nullable=True)
    file_url = Column(String(512), nullable=True)
    file_name = Column(String(255), nullable=True)
    parse_status = Column(String(16), nullable=False, default="pending")
    parse_result = Column(JSON, nullable=True)
    parse_error = Column(Text, nullable=True)
    operator_id = Column(BigInt, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class PotentialCustomerProfile(Base):
    """潜在客户画像表 potential_customer_profile（完整 DDL 见 docs/db_init.sql）。"""

    __tablename__ = "potential_customer_profile"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    visitor_session_id = Column(String(64), nullable=True)
    customer_name = Column(String(64), nullable=True)
    contact_info = Column(String(128), nullable=True)
    source_channel = Column(String(32), nullable=False, default="customer_agent")
    dimension_scores = Column(JSON, nullable=True)
    composite_score = Column(Numeric(5, 2), nullable=True)
    threshold_level = Column(String(32), nullable=False, default="unreached")
    has_competitor_flag = Column(Integer, nullable=False, default=0)
    formal_profile_id = Column(BigInt, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class CustomerProfile(Base):
    """正式客户画像表 customer_profile（完整 DDL 见 docs/db_init.sql）。"""

    __tablename__ = "customer_profile"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    customer_name = Column(String(64), nullable=True)
    contact_info = Column(String(128), nullable=True)
    source_id = Column(BigInt, nullable=True)
    rule_id = Column(BigInt, nullable=True)
    background_info = Column(JSON, nullable=True)
    match_result = Column(String(32), nullable=True)
    matched_product = Column(String(128), nullable=True)
    match_score = Column(Numeric(5, 2), nullable=True)
    match_reason = Column(Text, nullable=True)
    recommended_programs = Column(JSON, nullable=True)
    profile_stage = Column(String(16), nullable=False, default="formal")
    confidence_score = Column(Numeric(5, 2), nullable=True, default=100)
    is_reviewed = Column(Integer, nullable=False, default=0)
    review_comment = Column(String(512), nullable=True)
    evaluator_id = Column(BigInt, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class ProfileEvidence(Base):
    """M1-03 画像证据账本：只追加，历史证据置 superseded，不物理删除。"""

    __tablename__ = "profile_evidence"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    subject_type = Column(String(16), nullable=False)
    subject_id = Column(BigInt, nullable=False)
    field_key = Column(String(64), nullable=False)
    value_json = Column(JSON, nullable=True)
    raw_value = Column(String(1000), nullable=True)
    source_type = Column(String(32), nullable=False)
    source_ref = Column(String(128), nullable=True)
    operator_id = Column(BigInt, nullable=True)
    observed_at = Column(DateTime, nullable=False, default=datetime.now)
    base_prior = Column(Float, nullable=True)
    is_override = Column(Boolean, nullable=False, default=False)
    is_manual_lock = Column(Boolean, nullable=False, default=False)
    evidence_key = Column(String(191), nullable=False, unique=True)
    status = Column(String(16), nullable=False, default="active")
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class ProfileEvalSnapshot(Base):
    """M1-03 引擎评估快照：带主体评估时落历史，便于对比与追溯。"""

    __tablename__ = "profile_eval_snapshot"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    subject_type = Column(String(16), nullable=False)
    subject_id = Column(BigInt, nullable=False)
    product_line = Column(String(128), nullable=False, default="")
    rule_id = Column(BigInt, nullable=True)
    rule_version = Column(String(64), nullable=True)
    catalog_version = Column(String(32), nullable=True)
    input_hash = Column(String(64), nullable=True)
    input_json = Column(JSON, nullable=True)
    result_json = Column(JSON, nullable=False)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class ProfileReview(Base):
    """M1-05 人工复核记录：承载复核任务、改判结论、误判样本标记。"""

    __tablename__ = "profile_review"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    subject_type = Column(String(16), nullable=False)
    subject_id = Column(BigInt, nullable=False)
    product_line = Column(String(128), nullable=True)
    rule_id = Column(BigInt, nullable=True)
    snapshot_id = Column(BigInt, nullable=True)
    auto_result_json = Column(JSON, nullable=True)
    override_result_json = Column(JSON, nullable=True)
    review_status = Column(String(16), nullable=False, default="pending")
    review_decision = Column(String(16), nullable=True)
    review_note = Column(Text, nullable=True)
    is_misjudgment = Column(Boolean, nullable=False, default=False)
    reviewer_id = Column(BigInt, nullable=True)
    reviewer_role = Column(String(16), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_by = Column(BigInt, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class ProfileReviewConfig(Base):
    """M1-05 抽样复核配置（单行配置，id=1）。"""

    __tablename__ = "profile_review_config"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    enabled = Column(Boolean, nullable=False, default=True)
    sample_rate = Column(Float, nullable=False, default=0.1)
    product_line = Column(String(128), nullable=True)
    sample_mode = Column(String(32), nullable=False, default="random")
    confidence_threshold = Column(Float, nullable=True)
    updated_by = Column(BigInt, nullable=True)
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class CustomerReport(Base):
    """M1-06 单客户报告（与评估快照分离，可多版本）。"""

    __tablename__ = "customer_report"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    subject_type = Column(String(16), nullable=False)
    subject_id = Column(BigInt, nullable=False)
    product_line = Column(String(128), nullable=True)
    rule_id = Column(BigInt, nullable=True)
    report_json = Column(JSON, nullable=False)
    llm_mode = Column(String(16), nullable=True)
    generated_by = Column(BigInt, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class CustomerMergeLog(Base):
    """M1-07 归并留痕：保留被合并记录的原始快照。"""

    __tablename__ = "customer_merge_log"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    entity_type = Column(String(16), nullable=False, default="lead")
    source_id = Column(BigInt, nullable=False)
    target_id = Column(BigInt, nullable=False)
    snapshot_json = Column(JSON, nullable=True)
    operator_id = Column(BigInt, nullable=True)
    request_id = Column(String(64), nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class ComplianceRetentionConfig(Base):
    """M1-08 数据留存期配置。"""

    __tablename__ = "compliance_retention_config"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    data_type = Column(String(32), nullable=False, unique=True)
    retention_days = Column(Integer, nullable=False, default=365)
    enabled = Column(Boolean, nullable=False, default=True)
    updated_by = Column(BigInt, nullable=True)
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class ComplianceAccessLog(Base):
    """M1-08 敏感数据访问/导出授权留痕。"""

    __tablename__ = "compliance_access_log"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    operator_id = Column(BigInt, nullable=True)
    operator_role = Column(String(16), nullable=True)
    action = Column(String(32), nullable=False)
    target_table = Column(String(64), nullable=True)
    target_id = Column(String(64), nullable=True)
    fields_json = Column(JSON, nullable=True)
    purpose = Column(String(255), nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class ComplianceAuthorization(Base):
    """M1-08 客户数据使用授权登记。"""

    __tablename__ = "compliance_authorization"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    subject_type = Column(String(16), nullable=False, default="lead")
    subject_id = Column(BigInt, nullable=True)
    auth_type = Column(String(32), nullable=False, default="service_scope")
    auth_ref = Column(String(128), nullable=True)
    scope = Column(String(255), nullable=True)
    granted_by = Column(String(128), nullable=True)
    granted_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    status = Column(String(16), nullable=False, default="active")
    remark = Column(Text, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())


class BatchJob(Base):
    """M1-10 批量任务主表。"""

    __tablename__ = "batch_job"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    job_type = Column(String(32), nullable=False)
    status = Column(String(16), nullable=False, default="pending")
    total = Column(Integer, nullable=False, default=0)
    processed = Column(Integer, nullable=False, default=0)
    succeeded = Column(Integer, nullable=False, default=0)
    failed = Column(Integer, nullable=False, default=0)
    params_json = Column(JSON, nullable=True)
    created_by = Column(BigInt, nullable=True)
    created_role = Column(String(16), nullable=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())


class BatchJobItem(Base):
    """M1-10 批量任务单条：单条失败隔离与重试留痕。"""

    __tablename__ = "batch_job_item"
    __table_args__ = MYSQL_TABLE_ARGS

    id = Column(BigIntPK, primary_key=True, autoincrement=True)
    job_id = Column(BigInt, nullable=False, index=True)
    item_index = Column(Integer, nullable=False, default=0)
    item_data_json = Column(JSON, nullable=True)
    status = Column(String(16), nullable=False, default="pending")
    result_json = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    create_time = Column(DateTime, nullable=False, default=datetime.now, server_default=func.now())
    update_time = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now, server_default=func.now())
