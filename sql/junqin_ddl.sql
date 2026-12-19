-- 俊钦增量结构。依赖团队 35 表基线，执行顺序如下：
-- sql/base_sql -> sql/base_seed -> sql/junqin_ddl.sql -> sql/junqin_seed.sql
-- 本文件的加列和加索引操作只执行一次。已有补丁的库请先按下方说明核对，跳过已有项。
-- student_admin_service.status 追加 'returned' 枚举属于既有列修改，按“只增不改删”规则暂不纳入。
-- 建议经公共审核后合入 sql/base_sql。本地开发库可用 backend/junqin_service/init_db.py 兼容应用。
USE education_service;
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS student_activation_code (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    code VARCHAR(32) NOT NULL COMMENT '一次性学籍绑定码',
    student_id BIGINT UNSIGNED DEFAULT NULL COMMENT '已有学籍 ID，关联 student_info.id',
    student_no VARCHAR(32) DEFAULT NULL COMMENT '学号',
    phone VARCHAR(20) DEFAULT NULL COMMENT '限定激活手机号',
    target_user_id BIGINT UNSIGNED DEFAULT NULL COMMENT '限定激活账号 ID，关联 sys_user.id',
    school VARCHAR(128) DEFAULT NULL COMMENT '所在院校',
    major VARCHAR(128) DEFAULT NULL COMMENT '专业',
    grade VARCHAR(32) DEFAULT NULL COMMENT '年级',
    abroad_country VARCHAR(64) DEFAULT NULL COMMENT '留学国家',
    class_teacher_id BIGINT UNSIGNED DEFAULT NULL COMMENT '班主任账号 ID',
    issued_by BIGINT UNSIGNED DEFAULT NULL COMMENT '签发人账号 ID',
    status ENUM('unused','used','expired') NOT NULL DEFAULT 'unused' COMMENT '使用状态',
    used_by_user_id BIGINT UNSIGNED DEFAULT NULL COMMENT '激活人账号 ID',
    used_at DATETIME DEFAULT NULL COMMENT '激活时间',
    expire_time DATETIME NOT NULL COMMENT '失效时间',
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_activation_code (code),
    KEY idx_activation_phone (phone,student_no,status,expire_time),
    KEY idx_activation_target (target_user_id,status),
    KEY idx_activation_student (student_id,status),
    KEY idx_activation_expiry (status,expire_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='学籍激活与绑定码';

CREATE TABLE IF NOT EXISTS sys_auth_sms_code (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    phone VARCHAR(20) NOT NULL COMMENT '登录手机号',
    code CHAR(64) NOT NULL COMMENT '验证码摘要',
    scene VARCHAR(32) NOT NULL DEFAULT 'login' COMMENT '使用场景',
    expire_time DATETIME NOT NULL COMMENT '到期时间',
    used TINYINT NOT NULL DEFAULT 0 COMMENT '是否已使用',
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    KEY idx_sms (phone, scene, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='短信验证码记录';

CREATE TABLE IF NOT EXISTS sys_auth_session (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    session_token CHAR(64) NOT NULL COMMENT '会话令牌摘要',
    user_id BIGINT UNSIGNED NOT NULL COMMENT '账号 ID，关联 sys_user.id',
    role_code VARCHAR(32) NOT NULL COMMENT '登录角色编码',
    login_channel VARCHAR(32) NOT NULL COMMENT '登录渠道',
    expire_time DATETIME NOT NULL COMMENT '到期时间',
    revoked TINYINT NOT NULL DEFAULT 0 COMMENT '会话是否已撤销',
    pending_action JSON COMMENT '等待确认的操作预览',
    preview_expires DATETIME COMMENT '预览到期时间',
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_session_token (session_token),
    KEY idx_session_user (user_id,expire_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='用户登录会话';

CREATE TABLE IF NOT EXISTS integration_connector_config (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    connector_code VARCHAR(32) NOT NULL COMMENT '通道编码',
    connector_name VARCHAR(64) NOT NULL COMMENT '通道名称',
    mode ENUM('LOCAL_MOCK','WECHAT_SANDBOX','REMOTE_HTTP') NOT NULL DEFAULT 'LOCAL_MOCK' COMMENT '连接模式',
    base_url VARCHAR(512) COMMENT '外部服务基础地址',
    auth_type VARCHAR(32) NOT NULL DEFAULT 'none' COMMENT '鉴权方式',
    sim_behavior ENUM('normal','timeout','error') NOT NULL DEFAULT 'normal' COMMENT '模拟响应行为',
    sim_delay_ms INT UNSIGNED NOT NULL DEFAULT 40 COMMENT '模拟延迟（毫秒）',
    max_retries TINYINT UNSIGNED NOT NULL DEFAULT 3 COMMENT '首次调用后的最大重试次数',
    timeout_ms INT UNSIGNED NOT NULL DEFAULT 300 COMMENT '单次调用超时（毫秒）',
    enabled TINYINT NOT NULL DEFAULT 1 COMMENT '是否启用',
    last_health_status ENUM('unknown','healthy','retrying','unhealthy') NOT NULL DEFAULT 'unknown' COMMENT '最近健康状态',
    last_health_check_at DATETIME(3) COMMENT '最近健康检查时间',
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '记录更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_connector_code (connector_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='集成通道配置';

CREATE TABLE IF NOT EXISTS integration_sync_log (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键',
    idempotency_key VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL COMMENT '业务幂等键',
    connector_code VARCHAR(32) NOT NULL COMMENT '通道编码',
    direction ENUM('outbound','inbound') NOT NULL DEFAULT 'outbound' COMMENT '同步方向',
    biz_type VARCHAR(64) NOT NULL COMMENT '业务类型',
    biz_id BIGINT UNSIGNED NOT NULL COMMENT '关联业务记录 ID',
    action VARCHAR(64) NOT NULL COMMENT '业务动作',
    request_payload JSON NOT NULL COMMENT '请求载荷',
    response_payload JSON COMMENT '响应载荷',
    attempt_count INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '含初次调用和对账重试的累计调用数',
    attempt_log JSON NOT NULL COMMENT '历次调用记录',
    retry_count TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '本轮已安排的重试数',
    status ENUM('pending','success','retrying','failed') NOT NULL DEFAULT 'pending' COMMENT '同步状态',
    reconcile_status ENUM('unreconciled','matched','mismatch') NOT NULL DEFAULT 'unreconciled' COMMENT '对账状态',
    next_attempt_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '下次调度时间',
    lease_token CHAR(32) CHARACTER SET ascii COLLATE ascii_bin COMMENT '任务租约标识',
    latency_ms INT UNSIGNED COMMENT '调用耗时（毫秒）',
    error_message VARCHAR(255) COMMENT '失败原因',
    create_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '创建时间',
    update_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3) COMMENT '记录更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_idempotency_key (idempotency_key),
    KEY idx_sync_dispatch (status, next_attempt_at, id),
    KEY idx_sync_connector (connector_code, status),
    KEY idx_sync_business (biz_type, biz_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='集成同步与对账记录';

-- 已有库先单独查 information_schema.COLUMNS（TABLE_SCHEMA=DATABASE()，按 TABLE_NAME、COLUMN_NAME）
-- 及 information_schema.STATISTICS（同库同表，按 INDEX_NAME），仅对缺失项执行对应的 ADD 子句。
ALTER TABLE sys_user
    ADD COLUMN phone VARCHAR(20) COMMENT '登录手机号',
    ADD COLUMN wechat_unionid VARCHAR(64) COMMENT '微信开放平台统一标识',
    ADD INDEX idx_phone (phone);

ALTER TABLE student_admin_service
    ADD COLUMN return_time DATETIME COMMENT '销假时间',
    ADD COLUMN cancel_reason VARCHAR(255) COMMENT '撤销原因',
    ADD COLUMN timeout_reminded_at DATETIME COMMENT '最近超时提醒时间',
    ADD COLUMN remind_count INT NOT NULL DEFAULT 0 COMMENT '超时提醒次数',
    ADD COLUMN idempotency_key VARCHAR(64) COMMENT '业务幂等键',
    ADD UNIQUE INDEX uk_leave_idempotency (idempotency_key),
    ADD COLUMN version INT NOT NULL DEFAULT 1 COMMENT '并发校验版本号',
    ADD INDEX idx_jq_leave_due (service_type,status,create_time);

ALTER TABLE student_feedback_ticket
    ADD COLUMN attachment_urls JSON COMMENT '附件地址列表',
    ADD COLUMN summary_source VARCHAR(32) COMMENT '摘要来源',
    ADD COLUMN resolved_time DATETIME COMMENT '解决时间',
    ADD COLUMN due_time DATETIME COMMENT '处理期限',
    ADD COLUMN escalated_level TINYINT NOT NULL DEFAULT 0 COMMENT '升级级别',
    ADD COLUMN last_reminded_at DATETIME COMMENT '最近催办时间',
    ADD COLUMN idempotency_key VARCHAR(64) COMMENT '业务幂等键',
    ADD UNIQUE INDEX uk_ticket_idempotency (idempotency_key),
    ADD COLUMN version INT NOT NULL DEFAULT 1 COMMENT '并发校验版本号',
    ADD INDEX idx_jq_ticket_due (status,due_time);

ALTER TABLE student_score
    ADD COLUMN remark VARCHAR(255) COMMENT '成绩备注',
    ADD COLUMN idempotency_key VARCHAR(64) COMMENT '业务幂等键',
    ADD UNIQUE INDEX uk_score_idempotency (idempotency_key),
    ADD COLUMN version INT NOT NULL DEFAULT 1 COMMENT '并发校验版本号';
