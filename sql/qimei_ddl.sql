-- 文件: sql/qimei_ddl.sql
-- 说明: qimei 增量 DDL（只增不改删；MySQL 8.0 / utf8mb4_unicode_ci / InnoDB，不建物理外键）
-- 仅供新库在 base_sql、base_seed 后执行一次。末尾的 ADD COLUMN 不可重放。
-- 已有库按 information_schema.COLUMNS 与 migrations.EXTRA_COLUMNS 比对，只补缺失项。
USE `education_service`;
SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS `emotion_knowledge` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `code` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `emotion_tag` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `degree` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `severity` int NOT NULL,
  `keywords` json DEFAULT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `suggested_response` text COLLATE utf8mb4_unicode_ci,
  `source` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `source_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `is_crisis` int NOT NULL,
  `status` int NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `code` (`code`)
) ENGINE=InnoDB AUTO_INCREMENT=13 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `overseas_promo_video` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `video_url` varchar(512) COLLATE utf8mb4_unicode_ci NOT NULL,
  `cover_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `status` int NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=6 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `overseas_study_policy` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `summary` text COLLATE utf8mb4_unicode_ci,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `target_audience` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `discount_policy` text COLLATE utf8mb4_unicode_ci,
  `video_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` int NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=6 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `service_catalog` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `service_code` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `name` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `deliverables` text COLLATE utf8mb4_unicode_ci,
  `quantity_limit` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `revision_limit` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `third_party_fee_note` text COLLATE utf8mb4_unicode_ci,
  `refund_policy` text COLLATE utf8mb4_unicode_ci,
  `acceptance_criteria` text COLLATE utf8mb4_unicode_ci,
  `service_period` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `unit_price` decimal(12,2) NOT NULL,
  `active` int NOT NULL,
  `created_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `service_code` (`service_code`)
) ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_access_log` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `user_id` bigint DEFAULT NULL,
  `student_id` bigint DEFAULT NULL,
  `action` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `resource` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `result` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `ip` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_access_log_user_id` (`user_id`),
  KEY `ix_student_access_log_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=82 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_application_email` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `email_address` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `owner_type` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `authorization_status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `authorization_scope` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `authorized_by` bigint DEFAULT NULL,
  `authorized_at` datetime DEFAULT NULL,
  `revoked_at` datetime DEFAULT NULL,
  `note` text COLLATE utf8mb4_unicode_ci,
  `created_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `revision` INT NOT NULL DEFAULT 1,
  PRIMARY KEY (`id`),
  KEY `ix_student_application_email_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_application_task` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `task_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `owner_id` bigint DEFAULT NULL,
  `due_at` datetime DEFAULT NULL,
  `priority` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `completed_at` datetime DEFAULT NULL,
  `result` text COLLATE utf8mb4_unicode_ci,
  `student_visible` int NOT NULL,
  `reminder_sent_date` date DEFAULT NULL,
  `created_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `origin_key` VARCHAR(80),
  PRIMARY KEY (`id`),
  KEY `ix_student_application_task_student_id` (`student_id`),
  KEY `ix_student_application_task_owner_id` (`owner_id`),
  KEY `ix_student_application_task_application_id` (`application_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_authenticity_check` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `target_type` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `target_id` bigint NOT NULL,
  `student_declaration` int NOT NULL,
  `declaration_text` text COLLATE utf8mb4_unicode_ci,
  `declaration_at` datetime DEFAULT NULL,
  `consistency_status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `issue_detail` text COLLATE utf8mb4_unicode_ci,
  `checked_by` bigint DEFAULT NULL,
  `checked_at` datetime DEFAULT NULL,
  `source_evidence` json DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_authenticity_check_target_id` (`target_id`),
  KEY `ix_student_authenticity_check_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_charge_item` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `contract_id` bigint DEFAULT NULL,
  `student_id` bigint NOT NULL,
  `item_name` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `charge_type` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `amount` decimal(12,2) NOT NULL,
  `trigger_condition` text COLLATE utf8mb4_unicode_ci,
  `notified_before_charge` int NOT NULL,
  `notified_at` datetime DEFAULT NULL,
  `student_ack` int NOT NULL,
  `acked_at` datetime DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `evidence_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `note` text COLLATE utf8mb4_unicode_ci,
  `created_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `revision` INT NOT NULL DEFAULT 1,
  `currency` VARCHAR(3) NOT NULL DEFAULT 'CNY',
  `decision` VARCHAR(16),
  `terms_version` INT NOT NULL DEFAULT 1,
  PRIMARY KEY (`id`),
  KEY `ix_student_charge_item_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_chat_flow` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `session_id` bigint DEFAULT NULL,
  `flow_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `slots` json DEFAULT NULL,
  `stage` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `expires_at` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_chat_flow_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=16 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_chat_message` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `session_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `role` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `intent_code` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `memory_excluded` INT,
  PRIMARY KEY (`id`),
  KEY `ix_student_chat_message_session_id` (`session_id`),
  KEY `ix_student_chat_message_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=197 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_chat_session` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `last_intent` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `preferred_language` VARCHAR(16),
  `memory_after_id` BIGINT,
  PRIMARY KEY (`id`),
  KEY `ix_student_chat_session_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=62 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_communication_record` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `channel` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content` text COLLATE utf8mb4_unicode_ci,
  `occurred_at` datetime DEFAULT NULL,
  `recorded_by` bigint DEFAULT NULL,
  `participants` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `ai_summary` text COLLATE utf8mb4_unicode_ci,
  `ai_summary_confirmed` int NOT NULL,
  `confirmed_by` bigint DEFAULT NULL,
  `confirmed_at` datetime DEFAULT NULL,
  `todos` json DEFAULT NULL,
  `decisions` json DEFAULT NULL,
  `source` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_communication_record_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_competitiveness_analysis` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `summary` text COLLATE utf8mb4_unicode_ci,
  `result` json DEFAULT NULL,
  `basis` json DEFAULT NULL,
  `uncertainty` text COLLATE utf8mb4_unicode_ci,
  `model_used` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `is_fallback` int NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `confirmed_by` bigint DEFAULT NULL,
  `confirmed_at` datetime DEFAULT NULL,
  `created_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_competitiveness_analysis_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_consultant_handover` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `from_user_id` bigint NOT NULL,
  `to_user_id` bigint NOT NULL,
  `reason` text COLLATE utf8mb4_unicode_ci,
  `plan_summary` text COLLATE utf8mb4_unicode_ci,
  `decisions` text COLLATE utf8mb4_unicode_ci,
  `todos` json DEFAULT NULL,
  `risk_notes` text COLLATE utf8mb4_unicode_ci,
  `snapshot` json DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `created_by` bigint DEFAULT NULL,
  `accepted_by` bigint DEFAULT NULL,
  `accepted_at` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_consultant_handover_to_user_id` (`to_user_id`),
  KEY `ix_student_consultant_handover_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_custom_reminder` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `remind_at` datetime NOT NULL,
  `repeat_rule` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `source` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `sent_at` datetime DEFAULT NULL,
  `related_id` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `timezone` VARCHAR(40) NOT NULL DEFAULT 'Asia/Shanghai',
  PRIMARY KEY (`id`),
  KEY `ix_student_custom_reminder_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_deadline_reminder_log` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `deadline_id` bigint NOT NULL,
  `remind_days_before` int NOT NULL,
  `sent_date` date NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_deadline_reminder_daily` (`deadline_id`,`student_id`,`remind_days_before`,`sent_date`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_deadline_setting` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `deadline_id` bigint NOT NULL,
  `enabled` int NOT NULL,
  `remind_days` json DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_student_deadline` (`student_id`,`deadline_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_document` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `doc_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `version_no` int NOT NULL,
  `content` text COLLATE utf8mb4_unicode_ci,
  `file_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `change_note` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `previous_id` bigint DEFAULT NULL,
  `is_current` int NOT NULL,
  `status` varchar(24) COLLATE utf8mb4_unicode_ci NOT NULL,
  `student_confirmed` int NOT NULL,
  `student_confirmed_at` datetime DEFAULT NULL,
  `student_comment` text COLLATE utf8mb4_unicode_ci,
  `guardian_confirmed` int NOT NULL,
  `guardian_confirmed_at` datetime DEFAULT NULL,
  `guardian_comment` text COLLATE utf8mb4_unicode_ci,
  `rejected_by_role` varchar(16) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `reject_reason` text COLLATE utf8mb4_unicode_ci,
  `uploaded_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `outline` text COLLATE utf8mb4_unicode_ci,
  `ai_generated` int NOT NULL DEFAULT '0',
  `ai_model` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `strategy_id` bigint DEFAULT NULL,
  `contributors` json DEFAULT NULL,
  `authenticity_confirmed` int NOT NULL DEFAULT '0',
  `authenticity_confirmed_by` bigint DEFAULT NULL,
  `authenticity_confirmed_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_student_document_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=11 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_document_confirmation` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `document_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `confirmer_user_id` bigint NOT NULL,
  `confirmer_role` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `comment` text COLLATE utf8mb4_unicode_ci,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_document_confirmation_document_id` (`document_id`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_document_strategy` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `doc_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `core_theme` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `target_abilities` json DEFAULT NULL,
  `evidence` json DEFAULT NULL,
  `avoid_duplication` text COLLATE utf8mb4_unicode_ci,
  `content` text COLLATE utf8mb4_unicode_ci,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `created_by` bigint DEFAULT NULL,
  `confirmed_by` bigint DEFAULT NULL,
  `confirmed_at` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_document_strategy_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_email_digest` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `email_account_masked` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `subject` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `sender_masked` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `category` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `summary` text COLLATE utf8mb4_unicode_ci,
  `body_excerpt` text COLLATE utf8mb4_unicode_ci,
  `received_at` datetime DEFAULT NULL,
  `action_required` int NOT NULL,
  `acknowledged` int NOT NULL,
  `acknowledged_at` datetime DEFAULT NULL,
  `acknowledged_by` bigint DEFAULT NULL,
  `source` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `related_email_id` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `task_id` BIGINT,
  PRIMARY KEY (`id`),
  KEY `ix_student_email_digest_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_exam_application` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `exam_name` varchar(128) COLLATE utf8mb4_unicode_ci NOT NULL,
  `exam_type` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `exam_date` date DEFAULT NULL,
  `exam_location` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `notes` text COLLATE utf8mb4_unicode_ci,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `source` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_exam_application_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_guardian_authorization` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `guardian_user_id` bigint NOT NULL,
  `relation` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `scope` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `authorized_by` bigint DEFAULT NULL,
  `authorized_at` datetime DEFAULT NULL,
  `expires_at` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `visible_scopes` json DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_student_guardian_authorization_guardian_user_id` (`guardian_user_id`),
  KEY `ix_student_guardian_authorization_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_high_risk_alert` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `risk_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `risk_level` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `trigger_reason` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `evidence_message` text COLLATE utf8mb4_unicode_ci,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `is_false_positive` int NOT NULL,
  `teacher_id` bigint DEFAULT NULL,
  `follow_record` text COLLATE utf8mb4_unicode_ci,
  `notified` int NOT NULL,
  `source` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `resolved_time` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_high_risk_alert_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_human_handover` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `source_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `reason` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `detail` text COLLATE utf8mb4_unicode_ci,
  `handover_user_id` bigint DEFAULT NULL,
  `handover_role` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `accepted_at` datetime DEFAULT NULL,
  `closed_at` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_human_handover_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=6 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_life_interest` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `keyword` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `matched_policy_id` bigint DEFAULT NULL,
  `interested` int DEFAULT NULL,
  `preferred_country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `consultant_id` bigint DEFAULT NULL,
  `note` text COLLATE utf8mb4_unicode_ci,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_life_interest_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_lifecycle` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `current_stage` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `stage_started_at` datetime DEFAULT NULL,
  `notes` text COLLATE utf8mb4_unicode_ci,
  `updated_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_student_lifecycle_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_material` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `material_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `version_no` int NOT NULL,
  `file_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `content` text COLLATE utf8mb4_unicode_ci,
  `source` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `verify_status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `verify_note` text COLLATE utf8mb4_unicode_ci,
  `submit_status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `submit_deadline` date DEFAULT NULL,
  `is_current` int NOT NULL,
  `previous_id` bigint DEFAULT NULL,
  `uploaded_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `task_id` BIGINT,
  PRIMARY KEY (`id`),
  KEY `ix_student_material_application_id` (`application_id`),
  KEY `ix_student_material_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_notify_outbox` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `user_id` bigint NOT NULL,
  `notification_type` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `target_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `channels` json DEFAULT NULL,
  `related_type` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `related_id` bigint DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `is_mock` int NOT NULL,
  `response` text COLLATE utf8mb4_unicode_ci,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `is_read` int NOT NULL DEFAULT '0',
  `read_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_student_notify_outbox_user_id` (`user_id`)
) ENGINE=InnoDB AUTO_INCREMENT=109 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_offer` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `school` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `program` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `result_type` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `scholarship` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `deposit_amount` decimal(12,2) DEFAULT NULL,
  `deposit_deadline` date DEFAULT NULL,
  `acceptance_deadline` date DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `offer_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `notes` text COLLATE utf8mb4_unicode_ci,
  `received_at` date DEFAULT NULL,
  `decided_at` datetime DEFAULT NULL,
  `decided_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `revision` INT NOT NULL DEFAULT 1,
  PRIMARY KEY (`id`),
  KEY `ix_student_offer_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_operation_log` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `application_id` bigint DEFAULT NULL,
  `target_table` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `target_id` bigint DEFAULT NULL,
  `action` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `detail` text COLLATE utf8mb4_unicode_ci,
  `operator_id` bigint DEFAULT NULL,
  `operator_name` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_operation_log_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=95 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_overseas_resource` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `summary` text COLLATE utf8mb4_unicode_ci,
  `content` text COLLATE utf8mb4_unicode_ci,
  `url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `provider` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `cost_note` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `is_third_party` int NOT NULL,
  `status` int NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=10 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_pre_departure_item` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `category` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `due_at` date DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `completed_at` datetime DEFAULT NULL,
  `provider` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `estimated_cost` decimal(12,2) DEFAULT NULL,
  `responsibility_note` text COLLATE utf8mb4_unicode_ci,
  `is_third_party` int NOT NULL,
  `document_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `source` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_pre_departure_item_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_profile_detail` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `gpa` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `language_scores` json DEFAULT NULL,
  `academic_background` text COLLATE utf8mb4_unicode_ci,
  `experiences` json DEFAULT NULL,
  `career_goal` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `target_country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `target_major` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `strengths` text COLLATE utf8mb4_unicode_ci,
  `weaknesses` text COLLATE utf8mb4_unicode_ci,
  `source_notes` text COLLATE utf8mb4_unicode_ci,
  `confirmed_by_student` int NOT NULL,
  `confirmed_at` datetime DEFAULT NULL,
  `updated_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_student_profile_detail_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_progress_event` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `progress_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `event_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `detail` text COLLATE utf8mb4_unicode_ci,
  `stage` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `evidence` json DEFAULT NULL,
  `operator_id` bigint DEFAULT NULL,
  `operator_name` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_progress_event_student_id` (`student_id`),
  KEY `ix_student_progress_event_progress_id` (`progress_id`)
) ENGINE=InnoDB AUTO_INCREMENT=11 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_progress_sla_log` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `progress_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `level` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `reason` text COLLATE utf8mb4_unicode_ci,
  `sent_date` date NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_progress_sla_daily` (`progress_id`,`level`,`sent_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_referral` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `referrer_student_id` bigint NOT NULL,
  `referral_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `referee_name` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `referee_contact` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `referee_student_id` bigint DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `reward_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `referrer_discount_percent` decimal(5,2) NOT NULL,
  `referee_discount_percent` decimal(5,2) NOT NULL,
  `referrer_discount_code` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `referee_discount_code` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `reward_status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `note` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `enrolled_at` datetime DEFAULT NULL,
  `rewarded_at` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `referral_code` (`referral_code`),
  UNIQUE KEY `referrer_discount_code` (`referrer_discount_code`),
  UNIQUE KEY `referee_discount_code` (`referee_discount_code`),
  KEY `ix_student_referral_referrer_student_id` (`referrer_student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_satisfaction` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `contract_id` bigint DEFAULT NULL,
  `score` int NOT NULL,
  `comment` text COLLATE utf8mb4_unicode_ci,
  `survey_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `created_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_satisfaction_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_service_contract` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `service_id` bigint DEFAULT NULL,
  `service_name` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `contract_no` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `signed_at` datetime DEFAULT NULL,
  `start_date` date DEFAULT NULL,
  `end_date` date DEFAULT NULL,
  `total_amount` decimal(12,2) NOT NULL,
  `discount_amount` decimal(12,2) NOT NULL,
  `final_amount` decimal(12,2) NOT NULL,
  `payment_status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `contains` json DEFAULT NULL,
  `excludes` json DEFAULT NULL,
  `extra_charge_rules` text COLLATE utf8mb4_unicode_ci,
  `third_party_fee_note` text COLLATE utf8mb4_unicode_ci,
  `refund_terms` text COLLATE utf8mb4_unicode_ci,
  `acceptance_criteria` text COLLATE utf8mb4_unicode_ci,
  `student_confirmed` int NOT NULL,
  `confirmed_at` datetime DEFAULT NULL,
  `signed_by_student` bigint DEFAULT NULL,
  `notes` text COLLATE utf8mb4_unicode_ci,
  `created_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `revision` INT NOT NULL DEFAULT 1,
  `currency` VARCHAR(3) NOT NULL DEFAULT 'CNY',
  `decision` VARCHAR(16),
  PRIMARY KEY (`id`),
  UNIQUE KEY `contract_no` (`contract_no`),
  KEY `ix_student_service_contract_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_stage_deliverable` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `stage` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` text COLLATE utf8mb4_unicode_ci,
  `acceptance_criteria` text COLLATE utf8mb4_unicode_ci,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `delivered_by` bigint DEFAULT NULL,
  `delivered_at` datetime DEFAULT NULL,
  `accepted_by_student` int NOT NULL,
  `accepted_at` datetime DEFAULT NULL,
  `reject_reason` text COLLATE utf8mb4_unicode_ci,
  `evidence_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `revision` INT NOT NULL DEFAULT 1,
  PRIMARY KEY (`id`),
  KEY `ix_student_stage_deliverable_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_team_member` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `user_id` bigint DEFAULT NULL,
  `team_role` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `is_primary` int NOT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `assigned_by` bigint DEFAULT NULL,
  `assigned_at` datetime NOT NULL,
  `removed_at` datetime DEFAULT NULL,
  `note` text COLLATE utf8mb4_unicode_ci,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_student_team_member` (`student_id`,`user_id`,`team_role`),
  KEY `ix_student_team_member_student_id` (`student_id`),
  KEY `ix_student_team_member_user_id` (`user_id`)
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_upsell_consent` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `consent` int NOT NULL,
  `contact_preference` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `last_prompt_time` datetime DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=3 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_upsell_lead` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `interest_type` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `intended_country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `note` text COLLATE utf8mb4_unicode_ci,
  `source` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `zenan_lead_id` bigint DEFAULT NULL,
  `push_response` text COLLATE utf8mb4_unicode_ci,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_upsell_lead_student_id` (`student_id`)
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `wellbeing_content` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `content_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content` text COLLATE utf8mb4_unicode_ci,
  `media_url` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `tags` json DEFAULT NULL,
  `source` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` int NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB AUTO_INCREMENT=12 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 以下 ALTER 仅对 base_sql 已存在且 qimei 可写的表补充新列；执行前请先查 information_schema.COLUMNS 

-- 生活支持：学生社区帖子（贴吧式，公开帖可回复，私密帖仅作者可见）
CREATE TABLE IF NOT EXISTS `student_life_forum_post` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `visibility` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'public',
  `author_username` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `author_name` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `author_ip_country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` int NOT NULL DEFAULT 1,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_life_forum_post_student_id` (`student_id`),
  KEY `ix_student_life_forum_post_country` (`country`),
  KEY `ix_student_life_forum_post_category` (`category`),
  KEY `ix_student_life_forum_post_visibility` (`visibility`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 生活支持：学生社区回复（公开帖下所有人可见，回复人/楼主可删）
CREATE TABLE IF NOT EXISTS `student_life_forum_reply` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `post_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `author_username` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `author_name` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `author_ip_country` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` int NOT NULL DEFAULT 1,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_life_forum_reply_post_id` (`post_id`),
  KEY `ix_student_life_forum_reply_student_id` (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 学生助手上下文与长期记忆：会话滚动摘要
CREATE TABLE IF NOT EXISTS `student_chat_session_summary` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `session_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `summary` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `summary_json` json DEFAULT NULL,
  `through_message_id` bigint NOT NULL DEFAULT 0,
  `curated_through_message_id` bigint NOT NULL DEFAULT 0,
  `message_count` int NOT NULL DEFAULT 0,
  `source` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'rule',
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_student_chat_session_summary_session_id` (`session_id`),
  KEY `ix_student_chat_session_summary_student_id` (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 学生助手通用长期记忆（心理/高危内容不入此表）
CREATE TABLE IF NOT EXISTS `student_memory` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `kind` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'fact',
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `source` varchar(24) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'user_explicit',
  `source_message_id` bigint DEFAULT NULL,
  `confidence` float NOT NULL DEFAULT 1,
  `importance` float NOT NULL DEFAULT 0.5,
  `sensitivity` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'normal',
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'active',
  `valid_from` datetime DEFAULT NULL,
  `valid_to` datetime DEFAULT NULL,
  `supersedes_id` bigint DEFAULT NULL,
  `expires_at` datetime DEFAULT NULL,
  `candidate_reason` varchar(200) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `confirmed_at` datetime DEFAULT NULL,
  `last_recalled_at` datetime DEFAULT NULL,
  `recall_count` int NOT NULL DEFAULT 0,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_memory_student_id` (`student_id`),
  KEY `ix_student_memory_source_message_id` (`source_message_id`),
  KEY `ix_student_memory_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 学生助手大模型兜底调用台账（含上下文/缓存指标）
CREATE TABLE IF NOT EXISTS `student_ai_usage_log` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `scene` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL,
  `model` varchar(80) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `success` int NOT NULL DEFAULT 0,
  `prompt_tokens` int NOT NULL DEFAULT 0,
  `completion_tokens` int NOT NULL DEFAULT 0,
  `latency_ms` int NOT NULL DEFAULT 0,
  `error` varchar(300) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `context_chars` int NOT NULL DEFAULT 0,
  `context_tokens` int NOT NULL DEFAULT 0,
  `memory_count` int NOT NULL DEFAULT 0,
  `summary_chars` int NOT NULL DEFAULT 0,
  `prompt_cache_hit_tokens` int NOT NULL DEFAULT 0,
  `prompt_cache_miss_tokens` int NOT NULL DEFAULT 0,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_ai_usage_log_student_id` (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 以下为 models.NEW_TABLES 中此前尚未写入 DDL 的既有扩展表（按当前模型补齐）
CREATE TABLE IF NOT EXISTS `student_knowledge_evidence` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `school` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `project` varchar(128) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `intake` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `topic` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `audience` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `excerpt` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `version` int NOT NULL,
  `source_url` varchar(512) COLLATE utf8mb4_unicode_ci NOT NULL,
  `reviewed_on` date NOT NULL,
  `valid_until` date NOT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_student_knowledge_evidence_country` (`country`),
  KEY `ix_student_knowledge_evidence_school` (`school`),
  KEY `ix_student_knowledge_evidence_project` (`project`),
  KEY `ix_student_knowledge_evidence_intake` (`intake`),
  KEY `ix_student_knowledge_evidence_topic` (`topic`),
  KEY `ix_student_knowledge_evidence_version` (`version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_care_preference` (
  `student_id` bigint NOT NULL AUTO_INCREMENT,
  `mode` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `quiet_start` int NOT NULL,
  `quiet_end` int NOT NULL,
  `timezone` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL,
  `use_scores` int NOT NULL,
  `skip_date` date DEFAULT NULL,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_community_action` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `action` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `target_type` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `target_id` bigint NOT NULL,
  `peer_id` bigint DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `reason` varchar(300) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `result` VARCHAR(300),
  `reviewed_by` BIGINT,
  `reviewed_at` DATETIME,
  PRIMARY KEY (`id`),
  KEY `ix_student_community_action_student_id` (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_decision` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `actor_id` bigint NOT NULL,
  `object_type` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `object_id` bigint NOT NULL,
  `revision` int NOT NULL,
  `action` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `snapshot` json NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_decision_student_id` (`student_id`),
  KEY `ix_student_decision_object_id` (`object_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_notify_event` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `event_key` varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  `kind` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `source_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `user_id` bigint NOT NULL,
  `event_day` date NOT NULL,
  `days_before` int DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `attempts` int NOT NULL,
  `next_at` datetime DEFAULT NULL,
  `outbox_id` bigint DEFAULT NULL,
  `log_id` bigint DEFAULT NULL,
  `is_mock` int NOT NULL,
  `receipts` json NOT NULL,
  `revision` int NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_student_notify_event_event_key` (`event_key`),
  UNIQUE KEY `ix_student_notify_event_log_id` (`log_id`),
  KEY `ix_notify_event_due` (`status`, `next_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_forum_private_message` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `sender_student_id` bigint NOT NULL,
  `receiver_student_id` bigint NOT NULL,
  `sender_username` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `sensitive_terms` varchar(500) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_forum_private_message_sender_student_id` (`sender_student_id`),
  KEY `ix_student_forum_private_message_receiver_student_id` (`receiver_student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `overseas_school_knowledge` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `name` varchar(128) COLLATE utf8mb4_unicode_ci NOT NULL,
  `country` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `city` varchar(64) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `summary` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `keywords` varchar(512) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` int NOT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_knowledge_gap` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `session_id` bigint DEFAULT NULL,
  `question` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `topic` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `answer` text COLLATE utf8mb4_unicode_ci,
  `handled_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_knowledge_gap_student_id` (`student_id`),
  KEY `ix_student_knowledge_gap_session_id` (`session_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_chat_feedback` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `message_id` bigint NOT NULL,
  `student_id` bigint NOT NULL,
  `rating` int NOT NULL,
  `comment` varchar(500) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_chat_feedback_message_id` (`message_id`),
  KEY `ix_student_chat_feedback_student_id` (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_complaint` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `session_id` bigint DEFAULT NULL,
  `message_id` bigint DEFAULT NULL,
  `content` text COLLATE utf8mb4_unicode_ci NOT NULL,
  `summary` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '',
  `category` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT '其他',
  `summary_source` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'rule',
  `status` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'pending',
  `handler_id` bigint DEFAULT NULL,
  `handle_note` text COLLATE utf8mb4_unicode_ci,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_student_complaint_student_id` (`student_id`),
  KEY `ix_student_complaint_session_id` (`session_id`),
  KEY `ix_student_complaint_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_offer_change` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `student_id` bigint NOT NULL,
  `offer_id` bigint NOT NULL,
  `revision` int NOT NULL,
  `original` varchar(16) NOT NULL,
  `requested` varchar(16) NOT NULL,
  `status` varchar(16) NOT NULL DEFAULT 'pending',
  `reference` varchar(120) DEFAULT NULL,
  `reviewed_by` bigint DEFAULT NULL,
  `create_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_student_id` (`student_id`),
  KEY `idx_offer_id` (`offer_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_forum_chat_setting` (
  `student_id` bigint NOT NULL,
  `enabled` tinyint(1) NOT NULL DEFAULT 1,
  `anti_harassment` tinyint(1) NOT NULL DEFAULT 0,
  `show_online` tinyint(1) NOT NULL DEFAULT 1,
  `last_seen` datetime DEFAULT NULL,
  PRIMARY KEY (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `student_forum_chat_read` (
  `student_id` bigint NOT NULL,
  `peer_id` bigint NOT NULL,
  `read_through_id` bigint NOT NULL,
  PRIMARY KEY (`student_id`, `peer_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 以下 5 张基线表由 qimei 维护。仅新库执行一次，已有列切勿重复添加。
ALTER TABLE `student_psych_alert`
  ADD COLUMN `is_false_positive` INT NOT NULL DEFAULT 0,
  ADD COLUMN `emotion_degree` VARCHAR(16),
  ADD COLUMN `handover_user_id` BIGINT,
  ADD COLUMN `handover_role` VARCHAR(32),
  ADD COLUMN `handover_at` DATETIME;

ALTER TABLE `academic_deadline`
  ADD COLUMN `country` VARCHAR(64),
  ADD COLUMN `exam_name` VARCHAR(128);

ALTER TABLE `student_psych_profile`
  ADD COLUMN `emotion_degree` VARCHAR(16),
  ADD COLUMN `last_morning_greeting_date` DATE,
  ADD COLUMN `last_class_reminder_date` DATE,
  ADD COLUMN `last_silence_recall_time` DATETIME,
  ADD COLUMN `last_mood_check_date` DATE;

ALTER TABLE `student_psych_record`
  ADD COLUMN `emotion_degree` VARCHAR(16),
  ADD COLUMN `source` VARCHAR(32),
  ADD COLUMN `session_id` BIGINT,
  ADD COLUMN `message_id` BIGINT;

ALTER TABLE `application_progress`
  ADD COLUMN `sla_days` INT NOT NULL DEFAULT 7,
  ADD COLUMN `country` VARCHAR(64),
  ADD COLUMN `degree` VARCHAR(64),
  ADD COLUMN `intake` VARCHAR(64),
  ADD COLUMN `application_no` VARCHAR(128),
  ADD COLUMN `portal_url` VARCHAR(512),
  ADD COLUMN `submitted_at` DATETIME,
  ADD COLUMN `submitted_by` BIGINT,
  ADD COLUMN `confirmation_email` VARCHAR(255),
  ADD COLUMN `app_status` VARCHAR(16) NOT NULL DEFAULT 'active',
  ADD COLUMN `notes` TEXT,
  ADD COLUMN `priority` VARCHAR(16) DEFAULT 'normal';
