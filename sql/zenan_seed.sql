-- Zenan 成员种子数据（M3-12 写操作安全）。
-- 本功能只新增运行期产生的 write_operation_log / write_operation_event 记录，无固定种子数据。
-- 演示 / 测试用的 crm_lead 线索由 M1-08 或测试脚本在运行时写入，不在此处预置，避免污染基础数据。
-- 如需准备前端演示线索，请使用 INSERT IGNORE INTO crm_lead ... 显式主键的方式追加（参照 sql/readme.md 规则）。

-- M1-05 抽样复核配置单例。
INSERT IGNORE INTO `profile_review_config` (`id`, `enabled`, `sample_rate`) VALUES (1, 1, 0.1);

-- M1-08 数据留存期初始配置（显式主键，配合 UNIQUE(data_type) 保证重复执行幂等）。
INSERT IGNORE INTO `compliance_retention_config` (`id`, `data_type`, `retention_days`, `enabled`) VALUES
 (1, 'customer_source', 365, 1),
 (2, 'lead', 730, 1),
 (3, 'profile', 730, 1),
 (4, 'ai_audit_log', 730, 1),
 (5, 'compliance_access_log', 730, 1),
 (6, 'write_operation_log', 730, 1);
