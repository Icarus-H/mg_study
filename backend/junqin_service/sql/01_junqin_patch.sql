-- 在目标库执行。临时迁移过程只追加缺少的列、索引和枚举值。
SET NAMES utf8mb4;
DROP PROCEDURE IF EXISTS jq_add_missing;
DROP PROCEDURE IF EXISTS jq_leave_status;
DELIMITER $$
CREATE PROCEDURE jq_add_missing(IN tbl VARCHAR(64), IN part VARCHAR(64), IN ddl TEXT)
BEGIN
    SET @stmt=NULL;
    IF ddl LIKE 'INDEX %' OR ddl LIKE 'UNIQUE INDEX %' THEN
        IF NOT EXISTS (SELECT 1 FROM information_schema.statistics
                       WHERE table_schema=DATABASE() AND table_name=tbl AND index_name=part) THEN
            SET @stmt=CONCAT('ALTER TABLE ',tbl,' ADD ',ddl);
        END IF;
    ELSEIF NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_schema=DATABASE() AND table_name=tbl AND column_name=part) THEN
        SET @stmt=CONCAT('ALTER TABLE ',tbl,' ADD COLUMN ',part,' ',ddl);
    END IF;
    IF @stmt IS NOT NULL THEN
        PREPARE change_sql FROM @stmt;
        EXECUTE change_sql;
        DEALLOCATE PREPARE change_sql;
    END IF;
END$$

CREATE PROCEDURE jq_leave_status()
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema=DATABASE() AND table_name='student_admin_service'
               AND column_name='status' AND column_type NOT LIKE '%''returned''%') THEN
        ALTER TABLE student_admin_service MODIFY status
            ENUM('pending','approved','rejected','cancelled','returned') NOT NULL DEFAULT 'pending' COMMENT '审批状态';
    END IF;
END$$
DELIMITER ;

CALL jq_add_missing('sys_user','phone','VARCHAR(20)');
CALL jq_add_missing('sys_user','wechat_unionid','VARCHAR(64)');
CALL jq_add_missing('sys_user','idx_phone','INDEX idx_phone (phone)');

CALL jq_leave_status();
DROP PROCEDURE jq_leave_status;
CALL jq_add_missing('student_admin_service','return_time','DATETIME');
CALL jq_add_missing('student_admin_service','cancel_reason','VARCHAR(255)');
CALL jq_add_missing('student_admin_service','timeout_reminded_at','DATETIME');
CALL jq_add_missing('student_admin_service','remind_count','INT NOT NULL DEFAULT 0');
CALL jq_add_missing('student_admin_service','idempotency_key','VARCHAR(64)');
CALL jq_add_missing('student_admin_service','uk_leave_idempotency','UNIQUE INDEX uk_leave_idempotency (idempotency_key)');
CALL jq_add_missing('student_admin_service','version','INT NOT NULL DEFAULT 1');
CALL jq_add_missing('student_admin_service','idx_jq_leave_due','INDEX idx_jq_leave_due (service_type,status,create_time)');

CALL jq_add_missing('student_feedback_ticket','attachment_urls','JSON');
CALL jq_add_missing('student_feedback_ticket','summary_source','VARCHAR(32)');
CALL jq_add_missing('student_feedback_ticket','resolved_time','DATETIME');
CALL jq_add_missing('student_feedback_ticket','due_time','DATETIME');
CALL jq_add_missing('student_feedback_ticket','escalated_level','TINYINT NOT NULL DEFAULT 0');
CALL jq_add_missing('student_feedback_ticket','last_reminded_at','DATETIME');
CALL jq_add_missing('student_feedback_ticket','idempotency_key','VARCHAR(64)');
CALL jq_add_missing('student_feedback_ticket','uk_ticket_idempotency','UNIQUE INDEX uk_ticket_idempotency (idempotency_key)');
CALL jq_add_missing('student_feedback_ticket','version','INT NOT NULL DEFAULT 1');
CALL jq_add_missing('student_feedback_ticket','idx_jq_ticket_due','INDEX idx_jq_ticket_due (status,due_time)');

CALL jq_add_missing('student_score','remark','VARCHAR(255)');
CALL jq_add_missing('student_score','idempotency_key','VARCHAR(64)');
CALL jq_add_missing('student_score','uk_score_idempotency','UNIQUE INDEX uk_score_idempotency (idempotency_key)');
CALL jq_add_missing('student_score','version','INT NOT NULL DEFAULT 1');

DROP PROCEDURE jq_add_missing;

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
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    phone VARCHAR(20) NOT NULL,
    code CHAR(64) NOT NULL COMMENT '摘要',
    scene VARCHAR(32) NOT NULL DEFAULT 'login',
    expire_time DATETIME NOT NULL,
    used TINYINT NOT NULL DEFAULT 0,
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_sms (phone, scene, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sys_auth_session (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    session_token CHAR(64) NOT NULL UNIQUE COMMENT '令牌摘要',
    user_id BIGINT UNSIGNED NOT NULL,
    role_code VARCHAR(32) NOT NULL,
    login_channel VARCHAR(32) NOT NULL,
    expire_time DATETIME NOT NULL,
    revoked TINYINT NOT NULL DEFAULT 0,
    pending_action JSON,
    preview_expires DATETIME,
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_session_user (user_id,expire_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- M0-05：配置不含凭据。队列行与业务行同事务提交，分批取出后再调用外部系统。
CREATE TABLE IF NOT EXISTS integration_connector_config (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    connector_code VARCHAR(32) NOT NULL UNIQUE,
    connector_name VARCHAR(64) NOT NULL,
    mode ENUM('LOCAL_MOCK','WECHAT_SANDBOX','REMOTE_HTTP') NOT NULL DEFAULT 'LOCAL_MOCK',
    base_url VARCHAR(512),
    auth_type VARCHAR(32) NOT NULL DEFAULT 'none',
    sim_behavior ENUM('normal','timeout','error') NOT NULL DEFAULT 'normal',
    sim_delay_ms INT UNSIGNED NOT NULL DEFAULT 40,
    max_retries TINYINT UNSIGNED NOT NULL DEFAULT 3,
    timeout_ms INT UNSIGNED NOT NULL DEFAULT 300,
    enabled TINYINT NOT NULL DEFAULT 1,
    last_health_status ENUM('unknown','healthy','retrying','unhealthy') NOT NULL DEFAULT 'unknown',
    last_health_check_at DATETIME(3),
    create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS integration_sync_log (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    idempotency_key VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
    connector_code VARCHAR(32) NOT NULL,
    direction ENUM('outbound','inbound') NOT NULL DEFAULT 'outbound',
    biz_type VARCHAR(64) NOT NULL,
    biz_id BIGINT UNSIGNED NOT NULL,
    action VARCHAR(64) NOT NULL,
    request_payload JSON NOT NULL,
    response_payload JSON,
    attempt_count INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '含初次调用和对账重试的累计调用数',
    attempt_log JSON NOT NULL,
    retry_count TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '本轮已安排的重试数',
    status ENUM('pending','success','retrying','failed') NOT NULL DEFAULT 'pending',
    reconcile_status ENUM('unreconciled','matched','mismatch') NOT NULL DEFAULT 'unreconciled',
    next_attempt_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    lease_token CHAR(32) CHARACTER SET ascii COLLATE ascii_bin,
    latency_ms INT UNSIGNED,
    error_message VARCHAR(255),
    create_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
    update_time DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
    KEY idx_sync_dispatch (status, next_attempt_at, id),
    KEY idx_sync_connector (connector_code, status),
    KEY idx_sync_business (biz_type, biz_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
