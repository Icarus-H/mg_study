-- 文浩模块增量结构。先运行团队 base_sql，五张已有业务表沿用基础定义。
-- 只新增文浩的九张扩展表。业务关联使用索引，按应用层校验。
USE `education_service`;
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS `wh_setting` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `name` VARCHAR(96) NOT NULL,
    `value` JSON NOT NULL,
    `updated_by` BIGINT UNSIGNED NOT NULL,
    `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_name` (`name`),
    KEY `idx_updated_by` (`updated_by`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='模块配置及调度互斥记录（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_task_info` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `todo_id` BIGINT UNSIGNED NOT NULL,
    `business_key` CHAR(64) NOT NULL,
    `kind` VARCHAR(32) NOT NULL,
    `target_url` VARCHAR(512),
    `last_reminder` DATETIME,
    `daily_count` INT UNSIGNED NOT NULL DEFAULT 0,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_todo_id` (`todo_id`),
    UNIQUE KEY `uk_business_key` (`business_key`),
    KEY `idx_kind` (`kind`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='待办渠道和催办计数（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_task_history` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `todo_id` BIGINT UNSIGNED NOT NULL,
    `assignee_id` BIGINT UNSIGNED NOT NULL,
    `action` VARCHAR(32) NOT NULL,
    `event_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `log_ids` JSON,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_todo_id` (`todo_id`),
    KEY `idx_assignee_id` (`assignee_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='待办办理及推送历史（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_delivery` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `log_id` BIGINT UNSIGNED NOT NULL,
    `event_key` CHAR(64) NOT NULL,
    `fingerprint` CHAR(64) NOT NULL,
    `read_time` DATETIME,
    `todo_ids` JSON,
    `urgent` TINYINT NOT NULL DEFAULT 0,
    `simulated` TINYINT NOT NULL DEFAULT 0,
    `last_attempt` DATETIME,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_log_id` (`log_id`),
    UNIQUE KEY `uk_event_key` (`event_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='分渠道幂等投递与阅读状态（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_quality_session` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `session_id` VARCHAR(64) NOT NULL,
    `channel` VARCHAR(16) NOT NULL,
    `guest_hash` CHAR(64),
    `stars` TINYINT UNSIGNED,
    `resolved` VARCHAR(16),
    `feedback` TEXT,
    `sampled` TINYINT NOT NULL DEFAULT 0,
    `human` TINYINT NOT NULL DEFAULT 0,
    `risk` VARCHAR(16),
    `reasons` JSON NOT NULL,
    `stage` VARCHAR(20) NOT NULL DEFAULT 'none',
    `owner` BIGINT UNSIGNED,
    `todo_id` BIGINT UNSIGNED,
    `version` INT UNSIGNED NOT NULL DEFAULT 0,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_session_id` (`session_id`),
    KEY `idx_guest_hash` (`guest_hash`),
    KEY `idx_stage` (`stage`),
    KEY `idx_owner_stage` (`owner`, `stage`),
    KEY `idx_todo_id` (`todo_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='会话质检、评价与整改进度（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_quality_evidence` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `message_id` BIGINT UNSIGNED NOT NULL,
    `session_id` VARCHAR(64) NOT NULL,
    `event_id` VARCHAR(64) NOT NULL,
    `source` VARCHAR(16),
    `citation` VARCHAR(255),
    `agent_id` BIGINT UNSIGNED,
    `audit_id` BIGINT UNSIGNED,
    `risk` VARCHAR(16),
    `reason` VARCHAR(80),
    `blocked` TINYINT NOT NULL DEFAULT 0,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_message_id` (`message_id`),
    UNIQUE KEY `uk_session_id_event_id` (`session_id`, `event_id`),
    KEY `idx_agent_id` (`agent_id`),
    KEY `idx_audit_id` (`audit_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='会话消息引用、审计及风险凭据（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_quality_annotation` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `session_id` VARCHAR(64) NOT NULL,
    `message_id` BIGINT UNSIGNED,
    `operator_id` BIGINT UNSIGNED NOT NULL,
    `action` VARCHAR(32) NOT NULL,
    `category` VARCHAR(48),
    `note` TEXT,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    KEY `idx_session_id` (`session_id`),
    KEY `idx_message_id` (`message_id`),
    KEY `idx_operator_id` (`operator_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='人工标注和质检流转记录（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_faq_revision` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `faq_id` BIGINT UNSIGNED NOT NULL,
    `version` INT UNSIGNED NOT NULL,
    `editor` BIGINT UNSIGNED NOT NULL,
    `value` JSON NOT NULL,
    `created` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_faq_id_version` (`faq_id`, `version`),
    KEY `idx_editor` (`editor`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='人工审核问答版本（wenhao）';

CREATE TABLE IF NOT EXISTS `wh_reception` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    `sid` VARCHAR(64) NOT NULL COMMENT 'chat_session.session_id',
    `agent` BIGINT UNSIGNED NOT NULL,
    `todo` BIGINT UNSIGNED NOT NULL,
    `phase` VARCHAR(12) NOT NULL DEFAULT 'waiting',
    `created` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `last` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `attempts` INT UNSIGNED NOT NULL DEFAULT 0,
    `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_sid` (`sid`),
    KEY `idx_agent_phase` (`agent`, `phase`),
    KEY `idx_todo` (`todo`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='待接入与正在接待的会话（wenhao）';
