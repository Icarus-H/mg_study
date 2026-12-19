-- Zenan 写操作安全审计（M3-12）成员 DDL：只增不改删，仅包含 zenan 自有新表。
-- 依赖：sql/base_sql 中已建库 education_service（MySQL 8.0 / utf8mb4 / InnoDB）。
-- 执行顺序：base_sql → base_seed → lvqing_ddl → lvqing_seed → zenan_ddl → zenan_seed。
-- 说明：crm_lead 等既有表在 base_sql 中已存在，本文件不重复创建也不修改它们。

CREATE TABLE IF NOT EXISTS `write_operation_log` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `request_id` VARCHAR(64) NOT NULL COMMENT '写操作申请 ID（幂等键 / 确认令牌对应的操作 ID）',
    `operation_kind` VARCHAR(16) NOT NULL DEFAULT 'normal' COMMENT 'normal 普通写操作 | compensate 补偿操作',
    `compensate_of_request_id` VARCHAR(64) DEFAULT NULL COMMENT '补偿的原写操作 request_id',
    `action_id` VARCHAR(64) NOT NULL COMMENT '写操作 Action ID，如 crm.lead.update_status',
    `module_name` VARCHAR(64) NOT NULL,
    `title` VARCHAR(128) DEFAULT NULL COMMENT '操作标题',
    `summary` VARCHAR(512) DEFAULT NULL COMMENT '面向用户的中文操作摘要',
    `conversation_id` VARCHAR(64) NOT NULL,
    `turn_id` VARCHAR(64) NOT NULL COMMENT '识别到写意图的聊天轮次 turn_id',
    `confirm_turn_id` VARCHAR(64) DEFAULT NULL COMMENT '用户确认的聊天轮次 turn_id',
    `operator_id` BIGINT UNSIGNED NOT NULL,
    `operator_role` VARCHAR(16) NOT NULL,
    `primary_model` VARCHAR(64) NOT NULL COMMENT '发起写意图的主模型',
    `action_type` VARCHAR(16) NOT NULL COMMENT 'db_write | high_risk 等（传给审计）',
    `target_table` VARCHAR(64) NOT NULL,
    `target_id` VARCHAR(64) DEFAULT NULL,
    `target_label` VARCHAR(255) DEFAULT NULL,
    `before_json` JSON DEFAULT NULL,
    `after_json` JSON DEFAULT NULL,
    `changes_json` JSON DEFAULT NULL,
    `params_json` JSON DEFAULT NULL,
    `warnings_json` JSON DEFAULT NULL,
    `risk_level` VARCHAR(16) NOT NULL COMMENT 'low | medium | high',
    `requires_reason` TINYINT(1) NOT NULL DEFAULT 0,
    `reversible` TINYINT(1) NOT NULL DEFAULT 0,
    `reason` VARCHAR(512) DEFAULT NULL,
    `user_message` TEXT,
    `user_confirmation` TEXT,
    `plan_hash` VARCHAR(64) NOT NULL COMMENT '预案摘要（sha256），确认时重算比对防并发漂移',
    `status` VARCHAR(24) NOT NULL DEFAULT 'pending_confirm' COMMENT 'pending_confirm | pending_audit | rejected | executed | failed | cancelled | compensated',
    `compensated_by_request_id` VARCHAR(64) DEFAULT NULL COMMENT '已发起/完成的补偿操作 request_id',
    `confirm_token_hash` VARCHAR(64) DEFAULT NULL COMMENT '确认令牌 sha256，一次性，确认/取消/确认成功后清空',
    `confirm_expire_at` DATETIME DEFAULT NULL,
    `confirmed_by` BIGINT UNSIGNED DEFAULT NULL,
    `confirmed_at` DATETIME DEFAULT NULL,
    `audit_status` VARCHAR(16) DEFAULT NULL COMMENT 'approved | rejected | pending',
    `audit_model` VARCHAR(64) DEFAULT NULL,
    `audit_reason` TEXT,
    `audit_risk_level` VARCHAR(16) DEFAULT NULL,
    `audit_violations` JSON DEFAULT NULL,
    `audit_log_id` BIGINT UNSIGNED DEFAULT NULL COMMENT '本次审计写入 ai_audit_log 的主键（AuditService 回填）',
    `audit_json` JSON DEFAULT NULL,
    `result_json` JSON DEFAULT NULL,
    `error_message` TEXT,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_request_id` (`request_id`),
    KEY `idx_status` (`status`),
    KEY `idx_compensate_of` (`compensate_of_request_id`),
    KEY `idx_action_target` (`action_id`, `target_table`, `target_id`),
    KEY `idx_operator` (`operator_id`, `create_time`),
    KEY `idx_confirm_expire` (`confirm_expire_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='写操作预案 / 确认 / 审计 / 执行日志（Owner: zenan，表名待与 base_sql 整合确认）';

CREATE TABLE IF NOT EXISTS `write_operation_event` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `operation_id` BIGINT UNSIGNED NOT NULL COMMENT 'write_operation_log.id',
    `request_id` VARCHAR(64) NOT NULL,
    `event_type` VARCHAR(24) NOT NULL COMMENT 'proposed | audit_pending | audit_rejected | audit_unavailable | executed | execute_failed | plan_stale | cancelled | compensated 等',
    `operator_id` BIGINT UNSIGNED DEFAULT NULL,
    `detail_json` JSON DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_operation_id` (`operation_id`),
    KEY `idx_request_id` (`request_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='写操作事件流水（只追加，Owner: zenan）';

-- ============================================================
-- M1-03 画像规则引擎二期：证据账本 + 评估快照（只增不改 base 表）
-- ============================================================
CREATE TABLE IF NOT EXISTS `profile_evidence` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `subject_type` VARCHAR(16) NOT NULL COMMENT 'potential | formal',
    `subject_id` BIGINT UNSIGNED NOT NULL COMMENT 'potential_customer_profile.id 或 customer_profile.id',
    `field_key` VARCHAR(64) NOT NULL COMMENT '字段键（如 budget / intended_country）',
    `value_json` JSON DEFAULT NULL COMMENT '归一化后的字段值（原始 JSON 值）',
    `raw_value` VARCHAR(1000) DEFAULT NULL COMMENT '原始文本值（展示/追溯用）',
    `source_type` VARCHAR(32) NOT NULL COMMENT '来源先验类型：employee_verified/doc_extract/agent_chat/import/self_form/...',
    `source_ref` VARCHAR(128) DEFAULT NULL COMMENT '来源引用：source:<customer_source.id> / write:<request_id>',
    `operator_id` BIGINT UNSIGNED DEFAULT NULL COMMENT '操作人（人工录入/审核时）',
    `observed_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '证据观察时间（易变字段按此衰减）',
    `base_prior` DECIMAL(5,4) DEFAULT NULL COMMENT '证据先验（doc_extract 已乘抽取置信度）',
    `is_override` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否人工覆盖',
    `is_manual_lock` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否人工锁定（下次员工修改解锁）',
    `evidence_key` VARCHAR(191) NOT NULL COMMENT '去重键 sha256（主体+字段+来源+来源引用+值）',
    `status` VARCHAR(16) NOT NULL DEFAULT 'active' COMMENT 'active | superseded | merged',
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_evidence_key` (`evidence_key`),
    KEY `idx_subject_field` (`subject_type`, `subject_id`, `field_key`),
    KEY `idx_source_ref` (`source_type`, `source_ref`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-03 画像证据账本（只追加不物理删，Owner: zenan）';

CREATE TABLE IF NOT EXISTS `profile_eval_snapshot` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `subject_type` VARCHAR(16) NOT NULL COMMENT 'potential | formal',
    `subject_id` BIGINT UNSIGNED NOT NULL,
    `product_line` VARCHAR(128) NOT NULL DEFAULT '' COMMENT '主产品线（快照摘要）',
    `rule_id` BIGINT UNSIGNED DEFAULT NULL COMMENT '主产品命中的规则 ID',
    `rule_version` VARCHAR(64) DEFAULT NULL COMMENT '主产品规则版本',
    `catalog_version` VARCHAR(32) DEFAULT NULL COMMENT '维度目录版本',
    `input_hash` VARCHAR(64) DEFAULT NULL COMMENT '评估输入摘要 sha256',
    `input_json` JSON DEFAULT NULL COMMENT '评估输入原文（字段/证据/规则版本），供回测重算',
    `result_json` JSON NOT NULL COMMENT 'evaluate_profile 完整结果',
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_subject_time` (`subject_type`, `subject_id`, `create_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-03 画像评估快照（Owner: zenan）';

-- ============================================================
-- M1-04 ~ M1-10 / M3-01 ~ M3-03（Owner: zenan，只增不改 base 表结构；
-- crm_lead 的扩展列为 zenan 业务所需，使用 information_schema 做幂等追加）
-- ============================================================
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'crm_lead' AND COLUMN_NAME = 'merged_into_id'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `crm_lead` ADD COLUMN `merged_into_id` BIGINT UNSIGNED DEFAULT NULL COMMENT ''合并目标线索ID（被合并时写入）''',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'crm_lead' AND COLUMN_NAME = 'is_merged'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `crm_lead` ADD COLUMN `is_merged` TINYINT(1) NOT NULL DEFAULT 0 COMMENT ''是否已合并到其他线索 1=是''',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @sql := IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'crm_lead' AND INDEX_NAME = 'idx_merged_into') = 0,
    'ALTER TABLE `crm_lead` ADD KEY `idx_merged_into` (`merged_into_id`)',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

CREATE TABLE IF NOT EXISTS `profile_review` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `subject_type` VARCHAR(16) NOT NULL COMMENT 'potential | formal',
    `subject_id` BIGINT UNSIGNED NOT NULL,
    `product_line` VARCHAR(128) DEFAULT NULL,
    `rule_id` BIGINT UNSIGNED DEFAULT NULL,
    `snapshot_id` BIGINT UNSIGNED DEFAULT NULL COMMENT '抽样来源的 profile_eval_snapshot.id',
    `auto_result_json` JSON DEFAULT NULL COMMENT '复核时的自动评估结果快照',
    `override_result_json` JSON DEFAULT NULL COMMENT '人工改判结论',
    `review_status` VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending | reviewed',
    `review_decision` VARCHAR(16) DEFAULT NULL COMMENT 'approved | overridden | rejected',
    `review_note` TEXT,
    `is_misjudgment` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否误判样本 1=是',
    `reviewer_id` BIGINT UNSIGNED DEFAULT NULL,
    `reviewer_role` VARCHAR(16) DEFAULT NULL,
    `reviewed_at` DATETIME DEFAULT NULL,
    `created_by` BIGINT UNSIGNED DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_subject` (`subject_type`, `subject_id`),
    KEY `idx_status` (`review_status`),
    KEY `idx_misjudgment` (`is_misjudgment`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-05 人工复核与改判记录（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `profile_review_config` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `enabled` TINYINT(1) NOT NULL DEFAULT 1,
    `sample_rate` DOUBLE NOT NULL DEFAULT 0.1 COMMENT '抽样比例 0-1',
    `product_line` VARCHAR(128) DEFAULT NULL COMMENT '为空表示全部产品线',
    `sample_mode` VARCHAR(32) NOT NULL DEFAULT 'random' COMMENT 'random | low_confidence | high_risk | mixed',
    `confidence_threshold` DOUBLE DEFAULT NULL COMMENT '低置信度抽样阈值（默认 0.6）',
    `updated_by` BIGINT UNSIGNED DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-05 抽样复核配置（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `customer_report` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `subject_type` VARCHAR(16) NOT NULL COMMENT 'potential | formal',
    `subject_id` BIGINT UNSIGNED NOT NULL,
    `product_line` VARCHAR(128) DEFAULT NULL,
    `rule_id` BIGINT UNSIGNED DEFAULT NULL,
    `report_json` JSON NOT NULL COMMENT '报告正文（不含内部维度权重）',
    `llm_mode` VARCHAR(16) DEFAULT NULL COMMENT 'dify | mock / template',
    `generated_by` BIGINT UNSIGNED DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_subject_time` (`subject_type`, `subject_id`, `create_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-06 客户画像报告（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `customer_merge_log` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `entity_type` VARCHAR(16) NOT NULL DEFAULT 'lead',
    `source_id` BIGINT UNSIGNED NOT NULL,
    `target_id` BIGINT UNSIGNED NOT NULL,
    `snapshot_json` JSON DEFAULT NULL COMMENT '被合并记录合并前快照',
    `operator_id` BIGINT UNSIGNED DEFAULT NULL,
    `request_id` VARCHAR(64) DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_entity` (`entity_type`, `source_id`),
    KEY `idx_target` (`entity_type`, `target_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-07 客户归并留痕（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `compliance_retention_config` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `data_type` VARCHAR(32) NOT NULL COMMENT 'customer_source | lead | profile | ai_audit_log | compliance_access_log | write_operation_log',
    `retention_days` INT NOT NULL DEFAULT 365,
    `enabled` TINYINT(1) NOT NULL DEFAULT 1,
    `updated_by` BIGINT UNSIGNED DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_data_type` (`data_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-08 留存期配置（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `compliance_access_log` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `operator_id` BIGINT UNSIGNED DEFAULT NULL,
    `operator_role` VARCHAR(16) DEFAULT NULL,
    `action` VARCHAR(32) NOT NULL COMMENT 'view | list | export | writeback 等',
    `target_table` VARCHAR(64) DEFAULT NULL,
    `target_id` VARCHAR(64) DEFAULT NULL,
    `fields_json` JSON DEFAULT NULL,
    `purpose` VARCHAR(255) DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_operator_time` (`operator_id`, `create_time`),
    KEY `idx_target` (`target_table`, `target_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-08 数据访问/导出留痕（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `compliance_authorization` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `subject_type` VARCHAR(16) NOT NULL DEFAULT 'lead',
    `subject_id` BIGINT UNSIGNED DEFAULT NULL,
    `auth_type` VARCHAR(32) NOT NULL DEFAULT 'service_scope',
    `auth_ref` VARCHAR(128) DEFAULT NULL COMMENT '授权凭证/协议编号',
    `scope` VARCHAR(255) DEFAULT NULL,
    `granted_by` VARCHAR(128) DEFAULT NULL,
    `granted_at` DATETIME DEFAULT NULL,
    `expires_at` DATETIME DEFAULT NULL,
    `status` VARCHAR(16) NOT NULL DEFAULT 'active' COMMENT 'active | revoked | expired',
    `remark` TEXT,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_subject` (`subject_type`, `subject_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-08 客户数据授权登记（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `batch_job` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `job_type` VARCHAR(32) NOT NULL COMMENT 'extract_source | evaluate_subject | generate_report 等',
    `status` VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending | running | completed | partial_success | failed | cancelled',
    `total` INT NOT NULL DEFAULT 0,
    `processed` INT NOT NULL DEFAULT 0,
    `succeeded` INT NOT NULL DEFAULT 0,
    `failed` INT NOT NULL DEFAULT 0,
    `params_json` JSON DEFAULT NULL,
    `created_by` BIGINT UNSIGNED DEFAULT NULL,
    `created_role` VARCHAR(16) DEFAULT NULL,
    `error_message` TEXT,
    `started_at` DATETIME DEFAULT NULL,
    `finished_at` DATETIME DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_job_type` (`job_type`, `create_time`),
    KEY `idx_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-10 批量任务（Owner: zenan）';

CREATE TABLE IF NOT EXISTS `batch_job_item` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `job_id` BIGINT UNSIGNED NOT NULL,
    `item_index` INT NOT NULL DEFAULT 0,
    `item_data_json` JSON DEFAULT NULL,
    `status` VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending | success | failed',
    `result_json` JSON DEFAULT NULL,
    `error_message` TEXT,
    `attempts` INT NOT NULL DEFAULT 0,
    `started_at` DATETIME DEFAULT NULL,
    `finished_at` DATETIME DEFAULT NULL,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_job_index` (`job_id`, `item_index`),
    KEY `idx_status` (`job_id`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='M1-10 批量任务明细（Owner: zenan）';

SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'profile_eval_snapshot' AND COLUMN_NAME = 'input_json'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `profile_eval_snapshot` ADD COLUMN `input_json` JSON DEFAULT NULL COMMENT ''评估输入原文（字段/证据/规则版本），供回测重算''',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'profile_review' AND COLUMN_NAME = 'snapshot_id'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `profile_review` ADD COLUMN `snapshot_id` BIGINT UNSIGNED DEFAULT NULL COMMENT ''抽样来源的 profile_eval_snapshot.id''',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'profile_review' AND COLUMN_NAME = 'override_result_json'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `profile_review` ADD COLUMN `override_result_json` JSON DEFAULT NULL COMMENT ''人工改判结论''',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'profile_review_config' AND COLUMN_NAME = 'sample_mode'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `profile_review_config` ADD COLUMN `sample_mode` VARCHAR(32) NOT NULL DEFAULT ''random'' COMMENT ''random | low_confidence | high_risk | mixed''',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'profile_review_config' AND COLUMN_NAME = 'confidence_threshold'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `profile_review_config` ADD COLUMN `confidence_threshold` DOUBLE DEFAULT NULL COMMENT ''低置信度抽样阈值（默认 0.6）''',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 增量升级：已由旧版 DDL 建出的配置表补齐审计时间字段和自增主键元数据。
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'profile_review_config' AND COLUMN_NAME = 'create_time'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `profile_review_config` ADD COLUMN `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER `updated_by`',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @id_auto := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'profile_review_config'
      AND COLUMN_NAME = 'id' AND EXTRA LIKE '%auto_increment%'
);
SET @sql := IF(
    @id_auto = 0,
    'ALTER TABLE `profile_review_config` MODIFY COLUMN `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
SET @col_exists := (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'compliance_retention_config' AND COLUMN_NAME = 'create_time'
);
SET @sql := IF(
    @col_exists = 0,
    'ALTER TABLE `compliance_retention_config` ADD COLUMN `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP AFTER `updated_by`',
    'SELECT 1'
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
