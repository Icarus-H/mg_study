-- ============================================================
-- junjie · M3-06 组织架构查询 增量 DDL
-- 数据库: MySQL 8.0+ | education_service | utf8mb4_unicode_ci
-- 执行顺序: base_sql -> base_seed -> junjie_ddl.sql -> junjie_seed.sql
-- 边界: 只新增 junjie 名下字段/表；不修改 sys_user，不建物理外键
-- ============================================================

USE `education_service`;
SET NAMES utf8mb4;

-- 1) sys_organization 仅新增 duty 列。
-- MySQL 8.0 不支持 ADD COLUMN IF NOT EXISTS，先查 information_schema.COLUMNS。
SET @junjie_duty_exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'sys_organization'
      AND COLUMN_NAME = 'duty'
);

SET @junjie_duty_sql := IF(
    @junjie_duty_exists = 0,
    'ALTER TABLE `sys_organization` ADD COLUMN `duty` VARCHAR(500) DEFAULT NULL COMMENT ''部门职能（M3-06）'' AFTER `org_name`',
    'SELECT ''skip: sys_organization.duty already exists'' AS message'
);

PREPARE junjie_duty_stmt FROM @junjie_duty_sql;
EXECUTE junjie_duty_stmt;
DEALLOCATE PREPARE junjie_duty_stmt;

-- 2) 新建 junjie 名下的员工岗位表（逻辑关联 sys_user.id，不建物理外键）。
CREATE TABLE IF NOT EXISTS `org_position` (
    `id`            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '主键（种子数据与 user_id 对齐）',
    `user_id`       BIGINT UNSIGNED NOT NULL                COMMENT '员工 sys_user.id（逻辑外键，不建约束）',
    `position_name` VARCHAR(64)     NOT NULL                COMMENT '岗位名称',
    `job_duty`      VARCHAR(500)    DEFAULT NULL            COMMENT '岗位职责',
    `create_time`   DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `update_time`   DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_user_id` (`user_id`),
    KEY `idx_position_name` (`position_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='junjie M3-06 员工岗位与岗位职责';

-- ============================================================
-- junjie · M5-07 智能报告数据底座 增量 DDL
-- 只为 junjie 名下 report_generation 增加 sql_stats 快照 JSON 列；
-- 不修改既有列、不删除、不改写历史行。
-- ============================================================

-- 3) report_generation 仅新增 sql_stats 列。
-- MySQL 8.0 不支持 ADD COLUMN IF NOT EXISTS，先查 information_schema.COLUMNS。
SET @junjie_sql_stats_exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'report_generation'
      AND COLUMN_NAME = 'sql_stats'
);

SET @junjie_sql_stats_sql := IF(
    @junjie_sql_stats_exists = 0,
    'ALTER TABLE `report_generation` ADD COLUMN `sql_stats` JSON DEFAULT NULL COMMENT ''M5-07 SQL 指标与校验快照（JSON）'' AFTER `error_message`',
    'SELECT ''skip: report_generation.sql_stats already exists'' AS message'
);

PREPARE junjie_sql_stats_stmt FROM @junjie_sql_stats_sql;
EXECUTE junjie_sql_stats_stmt;
DEALLOCATE PREPARE junjie_sql_stats_stmt;

-- ============================================================
-- junjie · M5-06 报告通用能力 增量 DDL
-- 只新增版本/归档/确认/范围/模板/失败通知等列；不修改既有列与历史行。
-- ============================================================

-- 4) report_generation 增加版本、正式/当前标记、来源与通知状态列。
-- 以 is_formal 作为整组 ALTER 的幂等标记；整组 ALTER 在 MySQL 中原子执行。
SET @junjie_rg_m506_exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'report_generation'
      AND COLUMN_NAME = 'is_formal'
);

SET @junjie_rg_m506_sql := IF(
    @junjie_rg_m506_exists = 0,
    'ALTER TABLE `report_generation`
        ADD COLUMN `version_no` INT NOT NULL DEFAULT 1 COMMENT ''版本号（草稿预览为 0，确认归档或定时归档时递增）'' AFTER `id`,
        ADD COLUMN `is_formal` TINYINT(1) NOT NULL DEFAULT 0 COMMENT ''是否正式版本（0=预览草稿/失败，1=已确认归档）'' AFTER `version_no`,
        ADD COLUMN `is_current` TINYINT(1) NOT NULL DEFAULT 0 COMMENT ''是否当前正式版本'' AFTER `is_formal`,
        ADD COLUMN `source_report_id` BIGINT UNSIGNED DEFAULT NULL COMMENT ''重跑来源 report_generation.id'' AFTER `is_current`,
        ADD COLUMN `trigger_source` VARCHAR(24) NOT NULL DEFAULT ''manual'' COMMENT ''manual_preview/manual_rerun/scheduled/manual_schedule'' AFTER `source_report_id`,
        ADD COLUMN `schedule_id` BIGINT UNSIGNED DEFAULT NULL COMMENT ''关联 report_schedule.id（如有）'' AFTER `trigger_source`,
        ADD COLUMN `template_config` JSON DEFAULT NULL COMMENT ''模板展示配置（title/subtitle/footer）'' AFTER `schedule_id`,
        ADD COLUMN `department_scope` VARCHAR(128) DEFAULT NULL COMMENT ''数据范围对应的 sys_organization.org_name；NULL=全公司'' AFTER `template_config`,
        ADD COLUMN `confirmed_by` BIGINT UNSIGNED DEFAULT NULL COMMENT ''确认归档人 sys_user.id（定时自动归档为空）'' AFTER `department_scope`,
        ADD COLUMN `confirmed_at` DATETIME DEFAULT NULL COMMENT ''确认归档时间'' AFTER `confirmed_by`,
        ADD COLUMN `notification_status` VARCHAR(16) DEFAULT NULL COMMENT ''失败通知状态：sent/failed/partial/stub'' AFTER `confirmed_at`,
        ADD COLUMN `notification_error` VARCHAR(500) DEFAULT NULL COMMENT ''失败通知错误摘要'' AFTER `notification_status`',
    'SELECT ''skip: report_generation M5-06 columns already exist'' AS message'
);

PREPARE junjie_rg_m506_stmt FROM @junjie_rg_m506_sql;
EXECUTE junjie_rg_m506_stmt;
DEALLOCATE PREPARE junjie_rg_m506_stmt;

-- 5) report_schedule 增加调度名称、模板与范围列。
SET @junjie_rs_m506_exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'report_schedule'
      AND COLUMN_NAME = 'schedule_name'
);

SET @junjie_rs_m506_sql := IF(
    @junjie_rs_m506_exists = 0,
    'ALTER TABLE `report_schedule`
        ADD COLUMN `schedule_name` VARCHAR(128) DEFAULT NULL COMMENT ''调度名称'' AFTER `id`,
        ADD COLUMN `template_config` JSON DEFAULT NULL COMMENT ''生成报告时使用的模板配置'' AFTER `status`,
        ADD COLUMN `department_scope` VARCHAR(128) DEFAULT NULL COMMENT ''报告数据范围；NULL=全公司'' AFTER `template_config`',
    'SELECT ''skip: report_schedule M5-06 columns already exist'' AS message'
);

PREPARE junjie_rs_m506_stmt FROM @junjie_rs_m506_sql;
EXECUTE junjie_rs_m506_stmt;
DEALLOCATE PREPARE junjie_rs_m506_stmt;

-- ============================================================
-- junjie · M5-08 报告扩展与看板 增量 DDL
-- 复用 report_schedule 存储看板配置，新增两个可空/有默认值列，不改既有列。
-- ============================================================

-- 6) report_schedule 增加配置种类与看板配置 JSON。
SET @junjie_rs_m508_kind_exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'report_schedule'
      AND COLUMN_NAME = 'config_kind'
);
SET @junjie_rs_m508_kind_sql := IF(
    @junjie_rs_m508_kind_exists = 0,
    'ALTER TABLE `report_schedule` ADD COLUMN `config_kind` VARCHAR(16) NOT NULL DEFAULT ''report'' COMMENT ''配置种类：report=报告调度，dashboard=看板配置（不参与调度）'' AFTER `department_scope`',
    'SELECT ''skip: report_schedule.config_kind already exists'' AS message'
);
PREPARE junjie_rs_m508_kind_stmt FROM @junjie_rs_m508_kind_sql;
EXECUTE junjie_rs_m508_kind_stmt;
DEALLOCATE PREPARE junjie_rs_m508_kind_stmt;

SET @junjie_rs_m508_dashboard_exists := (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'report_schedule'
      AND COLUMN_NAME = 'dashboard_config'
);
SET @junjie_rs_m508_dashboard_sql := IF(
    @junjie_rs_m508_dashboard_exists = 0,
    'ALTER TABLE `report_schedule` ADD COLUMN `dashboard_config` JSON DEFAULT NULL COMMENT ''M5-08 看板配置：组件/顺序/筛选维度/刷新频率'' AFTER `config_kind`',
    'SELECT ''skip: report_schedule.dashboard_config already exists'' AS message'
);
PREPARE junjie_rs_m508_dashboard_stmt FROM @junjie_rs_m508_dashboard_sql;
EXECUTE junjie_rs_m508_dashboard_stmt;
DEALLOCATE PREPARE junjie_rs_m508_dashboard_stmt;
