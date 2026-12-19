# 2026-12-19 全队合流作战手册

> 合流会用稿 · 12 月 19 日取证，次日按 §5 执行。先开隔离库与只读面板。**整队真实写入暂缓**。本次仅静态核对，未启动队友进程、导库、切换开关或访问共享实例。下文“预计”均为按源码推导。

| 开会先点名 | 必须交回的证据 | 未通过时保留的范围 |
|---|---|---|
| 俊杰 | M0-04 路由、异模决策和日志 ID，驳回及断网均不落业务表 | 8005 组织和报告只读测试。禁放行 AI 写入 |
| 齐镁 | 补缺失导入、依赖、5 表及 28 列，带真实学生令牌通过 | 关闭 M4 扩展，只测俊钦学生业务 |
| 俊钦 × 文浩 | 通知服务头、深链、跨分钟幂等及待办闭环 | 单独验站内通知，外部通道和自动催办保持关闭 |
| 各 Owner | 确认增量版本、表写权、统一会话及返回字段白名单 | 未接鉴权的接口不进浏览器开放清单 |

取证固定为本地 `feat/junqin@ede728c` **加当前工作区**（包括未提交的 portal、SQL 和说明），`feat/zenan@7f9acbb`、`feat/lvqing@e1b9eae`、`feat/wenhao@e72036b`、`feat/junjie@db14e44`、`feat/qimei@e795a42`。队友证据用 `git ls-tree -r --name-only feat/<name>`、`git show feat/<name>:<path>` 复核。以下路径相对仓库根，服务内短路径相对 `backend/<name>_service/`。同名文件按 Owner 分支取证，勿用当前目录推断他人进度。

参考 [SQL 规约](../../sql/readme.md) · [表归属](../TEAM_DEV_GUIDE.md) · [M0-05 使用说明 §3–4](../模块功能使用说明/M0-05_系统集成适配层与统一网关_使用说明.md) · [12 月 18 日试联调记录](2026-12-18-teammate-dify-integration-notes.md) · [双端简报](2026-12-19-dual-web-ui-brief.md)

## §1 六人 SQL DDL / Seed 冲突与规范预检

### 1.1 先选唯一基线

- 六分支 `docs/db_init.sql`、`docs/db_seed.sql` 对应 Git 对象分别同为 `b62f390`、`718ecd6`。前者逐表 DROP 再建，后者普通 INSERT。Compose 首次初始化用此组。已有卷先查实际数据，不重跑、不和大种子叠加。
- 团队空库选 `sql/base_sql` → `sql/base_seed`。除俊杰缺这对文件，其余五分支分别同为 `9f615a5`、`f85a244`。两组建表体去空白后 35 张逐表一致，无列型差异，物理外键均 0。团队版 CREATE IF NOT EXISTS、INSERT IGNORE，角色和意图按业务键插入，未显式给 id。空库基线 5 角色、24 意图、另 33 表 2347 行。IGNORE 可能吞掉主键或业务唯一键冲突，必须核对行值及警告。
- 基线 28 表有 `update_time ON UPDATE CURRENT_TIMESTAMP`。`crm_follow_up, chat_session, chat_message, student_psych_record, report_generation, notification_log, ai_audit_log` 无该列。状态更新靠业务时间或 Owner 补方案。`ON UPDATE` 列属性合法，和禁止的 DML UPDATE 分开审核。

下表每格为两份 seed 的显式 ID 上界（均从 1 起）。小库每张表的 ID 都落在大库范围内，重复 ID 不保证同一内容。

| 基表 | docs → base | 基表 | docs → base | 基表 | docs → base |
|---|---|---|---|---|---|
| `sys_organization` | 4 → 15 | `sys_user` | 7 → 70 | `profile_rule` | 2 → 8 |
| `customer_source` | 3 → 60 | `customer_profile` | 2 → 50 | `potential_customer_profile` | 2 → 35 |
| `crm_lead` | 3 → 80 | `crm_follow_up` | 2 → 180 | `knowledge_base` | 3 → 40 |
| `faq_item` | 3 → 50 | `chat_session` | 2 → 60 | `chat_message` | 2 → 240 |
| `course_project` | 3 → 24 | `event_lecture` | 2 → 20 | `event_registration` | 2 → 100 |
| `student_info` | 3 → 45 | `student_score` | 3 → 200 | `academic_deadline` | 3 → 60 |
| `student_admin_service` | 2 → 80 | `student_psych_profile` | 3 → 45 | `student_psych_record` | 2 → 150 |
| `student_psych_alert` | 1 → 40 | `student_feedback_ticket` | 1 → 50 | `application_progress` | 2 → 65 |
| `employee_daily_report` | 1 → 120 | `onboarding_guide` | 2 → 20 | `todo_item` | 3 → 100 |
| `report_generation` | 1 → 30 | `report_schedule` | 2 → 8 | `overseas_life_knowledge` | 2 → 40 |
| `notification_log` | 2 → 150 | `ai_audit_log` | 1 → 100 | `llm_model_config` | 3 → 12 |

**登录锚点**　1 admin、2 manager_zhang、3 teacher_lin、4 sales_chen、5 stu_zhangmingyu、6 stu_lixinyi、7 stu_wanghaoyu 两组相同。大种子另有 8–15 员工、16–70 学生账号。`sys_user.id=5` 对应 `student_info.id=1`，班主任账号 3。58 个学生类型账号仅 45 条学籍，不能以账号 ID 当学籍 ID。基线密码哈希是占位，新增 phone 列也不会自动回填。用授权的隔离账号初始化流程生成有效哈希，现场只登记角色和测试 ID。另走注册得到 prospect，禁止按 role_id=6 写死。

### 1.2 增量决策表

五位队友 Git 树均未发现 `backend/*_service/sql/*` 脚本。下表文件均在 `sql/`。新表逐列索引在 1.4。六份 DDL 合计 76 张新表，表名无交集，均未见物理外键。仅以当前脚本完整建表时推算 35 + 5 + 13 + 1 + 9 + 1 + 47 = **111**，补齐齐镁缺表后预计 116。这里未计 ORM 额外建表，数字不代表已验收。

| Owner / 文件 | 基表影响、种子及碰撞 | 动作 |
|---|---|---|
| 俊钦 `junqin_ddl.sql`、`junqin_seed.sql` | sys_role 按唯一 role_code 追加 prospect，无显式 ID。连接器 1–5。行政服务 1001–1003、工单及成绩各 1001–1002，避开对应基线。未新增用户 | 补角色 ID 规范评审，查业务幂等键。服务私有 `sql/01_junqin_patch.sql`、`02_junqin_seed.sql` 走小库兼容流程，不混入。团队版 ALTER 不可重放 |
| 泽楠 `zenan_ddl.sql`、`zenan_seed.sql` | Owner DDL 对象 `7f256ae`，其他四份 `ab72847` 旧副本仅早期结构，seed `a9bf301` 仅注释。DDL 内写抽检配置 1 及按 data_type 唯一的三条自增留存配置。无账号 | 只取 Owner 版一次。配置移到显式 ID 的 seed，两个 config 缺 create_time，profile_review_config 主键非自增。复核证据状态和授权撤销的更新时间 |
| 吕庆 `lvqing_ddl.sql` | 新表唯一 session_id，未改 chat_session，无个人 seed、固定 ID 或账号 | 关自动灌数。`services/chat_service.py` 写文浩的 chat_session/chat_message，统一由文浩提供写入口 |
| 文浩 `wenhao_ddl.sql`、`wenhao_seed.sql` | 扩展表见下。基表 todo_item、chat_session、chat_message 各 810001–810002，notification_log、faq_item 各 810001。复用账号 1，mutex.updated_by=0 为系统占位 | 核对 wh_setting.name、session_id、event_key、business_key 和 todo_id，避免原库唯一键冲突后扩展行悬空。无新增账号 |
| 俊杰 `junjie_ddl.sql`、`junjie_seed.sql` | 组织 1–15 与基线重叠，后续 UPDATE 补 duty。岗位 id=user_id 为 2–4、8–15 | 暂扣整份 seed，拆出纯新增岗位。组织变更走公共审核。旧库分组判断不代替逐列检查 |
| 俊杰 `junjie_m5_02_seed.sql` | 重播角色 1–5、组织 1–15、账号 1–4 和 8–15，同名占位。DELETE 匹配 2026-11-02 至 06 旧模板日报，静态命中基线 1–70，含学生。再写 11 人 × 5 天，无显式主键，带 ON DUPLICATE KEY UPDATE | **隔离禁跑**。请换空日期、独立 ID、INSERT IGNORE，仅写日报，检查 employee_id + report_date 唯一键。不要用该脚本补登录 |
| 齐镁 `qimei_ddl.sql`、`qimei_seed.sql` | 47 表 id 全为有符号 bigint，37 表 update_time 只有默认值，无一自动刷新。5 表共 39 行，均在自有表，无账号 | 开库前请 Owner 提交 unsigned、更新时间、索引命名和迁移差集的合规版本。旧库不得自行 MODIFY |

### 1.3 已有表逐列核对与缺口

| 表 | 增量字段 / 索引 | 放行条件 |
|---|---|---|
| sys_user | phone VARCHAR(20)、wechat_unionid VARCHAR(64)、idx_phone（非唯一） | 确认手机号无歧义。user_type 仍只有 student、employee、admin，潜客靠 role_code 判定 |
| student_admin_service | return_time、cancel_reason、timeout_reminded_at、remind_count、idempotency_key、version，uk_leave_idempotency、idx_jq_leave_due | 基线 status 仅 pending/approved/rejected/cancelled，`app/services/business.py:leave_end` 写 returned。先由公共负责人评审枚举迁移，未完成禁止销假 |
| student_feedback_ticket | attachment_urls JSON、summary_source、resolved_time、due_time、escalated_level、last_reminded_at、idempotency_key、version，uk_ticket_idempotency、idx_jq_ticket_due | 验证到期扫描、附件及版本冲突 |
| student_score | remark、idempotency_key、version，uk_score_idempotency | 同学生、课程、学期去重 |
| crm_lead | merged_into_id、is_merged、idx_merged_into | 另查旧扩展表 profile_eval_snapshot.input_json、profile_review.snapshot_id / override_result_json、profile_review_config.sample_mode / confidence_threshold |
| sys_organization | duty VARCHAR(500) | 岗位 org_position.user_id 唯一 |
| report_generation | sql_stats、version_no、is_formal、is_current、source_report_id、trigger_source、schedule_id、template_config、department_scope、confirmed_by、confirmed_at、notification_status、notification_error | is_formal 存在也要查同组余列 |
| report_schedule | schedule_name、template_config、department_scope、config_kind、dashboard_config | schedule_name 同理，核对 dashboard 与 report 分流 |
| student_psych_alert | is_false_positive、emotion_degree、handover_user_id、handover_role、handover_at | 以下五行共 28 列仅见齐镁 `migrations.py:EXTRA_COLUMNS`，须补入版本化 SQL |
| academic_deadline | country、exam_name | 核对筛选字段 |
| student_psych_profile | emotion_degree、last_morning_greeting_date、last_class_reminder_date、last_silence_recall_time、last_mood_check_date | 禁下发心理画像 |
| student_psych_record | emotion_degree、source、session_id、message_id | 验证消息关联 |
| application_progress | sla_days、country、degree、intake、application_no、portal_url、submitted_at、submitted_by、confirmation_email、app_status、notes、priority | 脱敏并按本人筛选 |

齐镁 `models.py:NEW_TABLES` 有 52 表，脚本缺 `student_forum_private_message`、`overseas_school_knowledge`、`student_ai_usage_log`、`student_knowledge_gap`、`student_chat_feedback`。`student_high_risk_alert` 与 `student_psych_alert`、`student_chat_*` 与客服 `chat_*` 不是同表，禁止合并 ID。另有两项跨 Owner 写权必须明确。俊钦 `app/repositories/portal.py:promote` 直接增改齐镁 student_info，需评审委托范围、同事务与撤销旧会话方案。泽楠 `services/audit_service.py` 自写俊杰 ai_audit_log，失败仅警告，须改用统一审计并阻断失败写入。

### 1.4 逐表查验底稿

时间列 C 表示 create_time，A 表示 update_time 自动刷新，D 表示 update_time 仅默认值。`integration_sync_log` 为毫秒精度。横线表示脚本未预置该表数据。展开后可按列名查漏，不含索引名。

<details>
<summary>展开六份 DDL 的 76 张新表及种子 ID</summary>


**junqin**

| 表 | 业务列（省略 id、create_time、update_time） | 时间 | 种子 ID |
|---|---|---|---|
| `student_activation_code` | code, student_id, student_no, phone, target_user_id, school, major, grade, abroad_country, class_teacher_id, issued_by, status, used_by_user_id, used_at, expire_time | CA | — |
| `sys_auth_sms_code` | phone, code, scene, expire_time, used | C | — |
| `sys_auth_session` | session_token, user_id, role_code, login_channel, expire_time, revoked, pending_action, preview_expires | C | — |
| `integration_connector_config` | connector_code, connector_name, mode, base_url, auth_type, sim_behavior, sim_delay_ms, max_retries, timeout_ms, enabled, last_health_status, last_health_check_at | CA | 1–5 |
| `integration_sync_log` | idempotency_key, connector_code, direction, biz_type, biz_id, action, request_payload, response_payload, attempt_count, attempt_log, retry_count, status, reconcile_status, next_attempt_at, lease_token, latency_ms, error_message | CA | — |

**zenan**

| 表 | 业务列（省略 id、create_time、update_time） | 时间 | 种子 ID |
|---|---|---|---|
| `write_operation_log` | request_id, operation_kind, compensate_of_request_id, action_id, module_name, title, summary, conversation_id, turn_id, confirm_turn_id, operator_id, operator_role, primary_model, action_type, target_table, target_id, target_label, before_json, after_json, changes_json, params_json, warnings_json, risk_level, requires_reason, reversible, reason, user_message, user_confirmation, plan_hash, status, compensated_by_request_id, confirm_token_hash, confirm_expire_at, confirmed_by, confirmed_at, audit_status, audit_model, audit_reason, audit_risk_level, audit_violations, audit_log_id, audit_json, result_json, error_message | CA | — |
| `write_operation_event` | operation_id, request_id, event_type, operator_id, detail_json | C | — |
| `profile_evidence` | subject_type, subject_id, field_key, value_json, raw_value, source_type, source_ref, operator_id, observed_at, base_prior, is_override, is_manual_lock, evidence_key, status | C | — |
| `profile_eval_snapshot` | subject_type, subject_id, product_line, rule_id, rule_version, catalog_version, input_hash, input_json, result_json | C | — |
| `profile_review` | subject_type, subject_id, product_line, rule_id, snapshot_id, auto_result_json, override_result_json, review_status, review_decision, review_note, is_misjudgment, reviewer_id, reviewer_role, reviewed_at, created_by | CA | — |
| `profile_review_config` | enabled, sample_rate, product_line, sample_mode, confidence_threshold, updated_by | A | 1 |
| `customer_report` | subject_type, subject_id, product_line, rule_id, report_json, llm_mode, generated_by | C | — |
| `customer_merge_log` | entity_type, source_id, target_id, snapshot_json, operator_id, request_id | C | — |
| `compliance_retention_config` | data_type, retention_days, enabled, updated_by | A | 自增 ×3 |
| `compliance_access_log` | operator_id, operator_role, action, target_table, target_id, fields_json, purpose | C | — |
| `compliance_authorization` | subject_type, subject_id, auth_type, auth_ref, scope, granted_by, granted_at, expires_at, status, remark | C | — |
| `batch_job` | job_type, status, total, processed, succeeded, failed, params_json, created_by, created_role, error_message, started_at, finished_at | CA | — |
| `batch_job_item` | job_id, item_index, item_data_json, status, result_json, error_message, attempts, started_at, finished_at | CA | — |

**lvqing**

| 表 | 业务列（省略 id、create_time、update_time） | 时间 | 种子 ID |
|---|---|---|---|
| `lvqing_chat_session_channel` | session_id, source_channel, last_channel | CA | — |

**wenhao**

| 表 | 业务列（省略 id、create_time、update_time） | 时间 | 种子 ID |
|---|---|---|---|
| `wh_setting` | name, value, updated_by, updated_at | CA | 810001–810003 |
| `wh_task_info` | todo_id, business_key, kind, target_url, last_reminder, daily_count | CA | 810001–810002 |
| `wh_task_history` | todo_id, assignee_id, action, event_time, log_ids | CA | 810001 |
| `wh_delivery` | log_id, event_key, fingerprint, read_time, todo_ids, urgent, simulated, last_attempt | CA | 810001 |
| `wh_quality_session` | session_id, channel, guest_hash, stars, resolved, feedback, sampled, human, risk, reasons, stage, owner, todo_id, version | CA | 810001–810002 |
| `wh_quality_evidence` | message_id, session_id, event_id, source, citation, agent_id, audit_id, risk, reason, blocked | CA | 810001–810002 |
| `wh_quality_annotation` | session_id, message_id, operator_id, action, category, note | CA | 810001 |
| `wh_faq_revision` | faq_id, version, editor, value, created | CA | 810001 |
| `wh_reception` | sid, agent, todo, phase, created, last, attempts | CA | 810002 |

**junjie**

| 表 | 业务列（省略 id、create_time、update_time） | 时间 | 种子 ID |
|---|---|---|---|
| `org_position` | user_id, position_name, job_duty | CA | 2,3,4,8,9,10,11,12,13,14,15 |

**qimei**

| 表 | 业务列（省略 id、create_time、update_time） | 时间 | 种子 ID |
|---|---|---|---|
| `emotion_knowledge` | code, emotion_tag, category, degree, severity, keywords, description, suggested_response, source, source_url, is_crisis, status | CD | 1–12 |
| `overseas_promo_video` | country, title, video_url, cover_url, description, status | CD | 1–5 |
| `overseas_study_policy` | country, title, summary, content, target_audience, discount_policy, video_url, status | CD | 1–5 |
| `service_catalog` | service_code, name, category, description, deliverables, quantity_limit, revision_limit, third_party_fee_note, refund_policy, acceptance_criteria, service_period, unit_price, active, created_by | CD | 1–6 |
| `student_access_log` | user_id, student_id, action, resource, result, ip | C | — |
| `student_application_email` | student_id, application_id, email_address, owner_type, authorization_status, authorization_scope, authorized_by, authorized_at, revoked_at, note, created_by | CD | — |
| `student_application_task` | student_id, application_id, task_type, title, description, owner_id, due_at, priority, status, completed_at, result, student_visible, reminder_sent_date, created_by | CD | — |
| `student_authenticity_check` | student_id, target_type, target_id, student_declaration, declaration_text, declaration_at, consistency_status, issue_detail, checked_by, checked_at, source_evidence, status | CD | — |
| `student_charge_item` | contract_id, student_id, item_name, charge_type, amount, trigger_condition, notified_before_charge, notified_at, student_ack, acked_at, status, evidence_url, note, created_by | CD | — |
| `student_chat_flow` | student_id, session_id, flow_type, slots, stage, status, expires_at | CD | — |
| `student_chat_message` | session_id, student_id, role, content, intent_code | C | — |
| `student_chat_session` | student_id, title, last_intent, status | CD | — |
| `student_communication_record` | student_id, application_id, channel, title, content, occurred_at, recorded_by, participants, ai_summary, ai_summary_confirmed, confirmed_by, confirmed_at, todos, decisions, source | CD | — |
| `student_competitiveness_analysis` | student_id, application_id, summary, result, basis, uncertainty, model_used, is_fallback, status, confirmed_by, confirmed_at, created_by | C | — |
| `student_consultant_handover` | student_id, from_user_id, to_user_id, reason, plan_summary, decisions, todos, risk_notes, snapshot, status, created_by, accepted_by, accepted_at | CD | — |
| `student_custom_reminder` | student_id, title, remind_at, repeat_rule, source, status, sent_at, related_id | CD | — |
| `student_deadline_reminder_log` | student_id, deadline_id, remind_days_before, sent_date, status | C | — |
| `student_deadline_setting` | student_id, deadline_id, enabled, remind_days | CD | — |
| `student_document` | student_id, doc_type, title, version_no, content, file_url, change_note, previous_id, is_current, status, student_confirmed, student_confirmed_at, student_comment, guardian_confirmed, guardian_confirmed_at, guardian_comment, rejected_by_role, reject_reason, uploaded_by, outline, ai_generated, ai_model, strategy_id, contributors, authenticity_confirmed, authenticity_confirmed_by, authenticity_confirmed_at | CD | — |
| `student_document_confirmation` | document_id, student_id, confirmer_user_id, confirmer_role, status, comment | C | — |
| `student_document_strategy` | student_id, application_id, doc_type, core_theme, target_abilities, evidence, avoid_duplication, content, status, created_by, confirmed_by, confirmed_at | CD | — |
| `student_email_digest` | student_id, application_id, email_account_masked, subject, sender_masked, category, summary, body_excerpt, received_at, action_required, acknowledged, acknowledged_at, acknowledged_by, source, related_email_id | CD | — |
| `student_exam_application` | student_id, country, exam_name, exam_type, exam_date, exam_location, notes, status, source | CD | — |
| `student_guardian_authorization` | student_id, guardian_user_id, relation, scope, status, authorized_by, authorized_at, expires_at, visible_scopes | CD | — |
| `student_high_risk_alert` | student_id, risk_type, risk_level, trigger_reason, evidence_message, status, is_false_positive, teacher_id, follow_record, notified, source, resolved_time | CD | — |
| `student_human_handover` | student_id, source_type, reason, detail, handover_user_id, handover_role, status, accepted_at, closed_at | CD | — |
| `student_life_interest` | student_id, country, keyword, matched_policy_id, interested, preferred_country, status, consultant_id, note | CD | — |
| `student_lifecycle` | student_id, current_stage, stage_started_at, notes, updated_by | CD | — |
| `student_material` | student_id, application_id, material_type, title, version_no, file_url, content, source, verify_status, verify_note, submit_status, submit_deadline, is_current, previous_id, uploaded_by | CD | — |
| `student_notify_outbox` | user_id, notification_type, title, content, target_url, channels, related_type, related_id, status, is_mock, response, is_read, read_at | C | — |
| `student_offer` | student_id, application_id, school, program, country, result_type, scholarship, deposit_amount, deposit_deadline, acceptance_deadline, status, offer_url, notes, received_at, decided_at, decided_by | CD | — |
| `student_operation_log` | student_id, application_id, target_table, target_id, action, detail, operator_id, operator_name | C | — |
| `student_overseas_resource` | country, category, title, summary, content, url, provider, cost_note, is_third_party, status | CD | — |
| `student_pre_departure_item` | student_id, category, title, description, due_at, status, completed_at, provider, estimated_cost, responsibility_note, is_third_party, document_url, source | CD | — |
| `student_profile_detail` | student_id, gpa, language_scores, academic_background, experiences, career_goal, target_country, target_major, strengths, weaknesses, source_notes, confirmed_by_student, confirmed_at, updated_by | CD | — |
| `student_progress_event` | progress_id, student_id, event_type, title, detail, stage, evidence, operator_id, operator_name | C | — |
| `student_progress_sla_log` | progress_id, student_id, level, reason, sent_date | C | — |
| `student_referral` | referrer_student_id, referral_code, referee_name, referee_contact, referee_student_id, status, reward_type, referrer_discount_percent, referee_discount_percent, referrer_discount_code, referee_discount_code, reward_status, note, enrolled_at, rewarded_at | CD | — |
| `student_satisfaction` | student_id, contract_id, score, comment, survey_type, created_by | C | — |
| `student_service_contract` | student_id, service_id, service_name, contract_no, signed_at, start_date, end_date, total_amount, discount_amount, final_amount, payment_status, status, contains, excludes, extra_charge_rules, third_party_fee_note, refund_terms, acceptance_criteria, student_confirmed, confirmed_at, signed_by_student, notes, created_by | CD | — |
| `student_stage_deliverable` | student_id, stage, title, description, acceptance_criteria, status, delivered_by, delivered_at, accepted_by_student, accepted_at, reject_reason, evidence_url | CD | — |
| `student_team_member` | student_id, user_id, team_role, is_primary, status, assigned_by, assigned_at, removed_at, note | CD | — |
| `student_upsell_consent` | student_id, consent, contact_preference, last_prompt_time | CD | — |
| `student_upsell_lead` | student_id, interest_type, intended_country, note, source, status, zenan_lead_id, push_response | CD | — |
| `wellbeing_content` | content_type, country, title, content, media_url, tags, source, status | CD | 1–11 |
| `student_life_forum_post` | student_id, country, category, title, content, visibility, author_username, author_name, author_ip_country, status | CD | — |
| `student_life_forum_reply` | post_id, student_id, author_username, author_name, author_ip_country, content, status | CD | — |

</details>

## §2 六服务与统一网关改造蓝图

### 2.1 服务启动卡

合流后的独立环境，各开一个 PowerShell 窗口，从仓库根开始，激活对应服务虚拟环境，按各自依赖清单安装。业务只监听回环，网关负责可信内网入口。所有健康探针均 GET，除特别注明均查顶层 `/health`。路径与 CORS 据各 `main.py`，文浩还要看 `__main__.py`。

| 端口 / 前缀 | 工作目录与启动命令 | 健康含义 / CORS | 身份与必须先做的事 |
|---|---|---|---|
| 8001 `/api/junqin` | `backend/junqin_service`，`python -m uvicorn main:app --host 127.0.0.1 --port 8001` | code 0，service=junqin_service，仅进程。无服务级 CORS | 业务 X-Session-Token。注册和访客咨询可匿名。`MYSQL_*`、`SCAN_INTERVAL=0`，先关自动扫描。出站 worker 仍会启动，须空隔离队列 |
| 8002 `/api/zenan` | 根，`python -m uvicorn backend.zenan_service.main:app --host 127.0.0.1 --port 8002` | status、audit_mode、llm_extract_mode，不查库。来源/方法/头 *，无凭据 | 未统一验会话，operator_id / operator_role 可由请求提供。`DB_DSN` 或 MYSQL_*，`ZENAN_DB_FALLBACK=false`。服务端重建操作者 |
| 8003 `/api/lvqing` | 根，`python -m uvicorn backend.lvqing_service.main:app --host 127.0.0.1 --port 8003` | 顶层 service/version，另查 `/api/lvqing/health` 的 database=ok、sqlite_fallback=false、mock_base_services=false、mock_llm=false。三项 *，无凭据 | 客服及部分管理操作无统一校验，不能信 user_id。`DB_DSN`，`LVQING_DB_FALLBACK`、`LVQING_AUTO_SEED`、`LVQING_AUTO_INGEST`、`MOCK_LLM` 均 false，留意 create_all |
| 8004 `/api/wenhao` | `backend`，首次经审核后 `python -m wenhao_service --install`，再 `python -m wenhao_service` | service=wenhao，缺 wh_setting.mutex 记录报 503，表异常 500。无 CORS | X-Session-Token 经 shared.require_context，访客 X-Visitor-Token，服务 X-Service-Key。`DB_DSN`，模块 .env 优先。禁用 --demo（SQLite）。仅启动 main 模块缺完整套件 |
| 8005 `/api/junjie` | `backend/junjie_service`，`python -m uvicorn main:app --host 127.0.0.1 --port 8005` | database、report_scheduler、modules、version，数据库异常 503/5000。无 CORS | 部分报告 X-User-Id 查库，缺失可能 HTTP 200/code 4003。组织、部分统计、钻取和旧汇总未验身份。`MYSQL_*`，`REPORT_SCHEDULER_ENABLED=false`，NOTIFICATION_BASE_URL 空时为 stub |
| 8006 `/api/qimei` | `backend/qimei_service`，补件后 `python -m uvicorn main:app --host 127.0.0.1 --port 8006` | 顶层裸 status=ok，无 code。改探 `/api/qimei/health` 才有标准封装。三项 *，无凭据 | `deps.py` 用 X-Session-Token，演示 Bearer 与它互斥，双头 401。绑定回调另见 §4。`QIMEI_DB_URL`，关 QIMEI_AUTO_MIGRATE、QIMEI_SCHEDULER_ENABLED、QIMEI_REMINDER_SCAN_ON_STARTUP、QIMEI_DEV_LOGIN，开 QIMEI_SHARED_AUTH_ENABLED |

**启动前阻断项**

1. 齐镁 `routers/chat.py`、`routers/ops.py` 顶层引用 `services/dify_service.py`、`services/recall_service.py`，分支未见相应模块或服务 requirements.txt。请补文件和依赖锁定版本，先跑导入及健康测试。真实会话须 `MOCK_BASE_SERVICES=false` 且俊钦 `DEMO_ENABLED=false`，否则齐镁拒绝 demo_enabled。要求 role_code=student 且学籍有效，不能仅看 user_type。
2. 文浩按 `dify/wenhao/preflight/README.md` 补外置 kb（含 faq_master_v1.csv、kb_catalog_v1.csv），核对 --install 的导入与 mutex，配置质检负责人、接待名单和超时。未补齐不验全套知识检索。服务全模式自带每分钟调度，配置外发前查队列。
3. 两个匿名服务及俊杰旧入口先限回环和准入清单。各进程核对实际 MySQL 库名、连接方式及出站模式，禁靠 HTTP 200 判定真联调。

### 2.2 网关最小改造（俊钦，待实施）

[backend/gateway/main.py](../../backend/gateway/main.py) 已有 MEMBERS、UPSTREAMS 与六路 `/api/{member}/{path:path}`。`<大写成员>_PORT` 覆盖端口，吕庆兼容 LVQIN_PORT。现 `/` 重定向 `/junqin_web/`，只挂 junqin_web、wechat_app。`python backend/gateway/main.py` 从根启动，默认 GATEWAY_HOST=127.0.0.1、GATEWAY_PORT=8000。

| 改动点 | 要实施的行为 | 负向验收 |
|---|---|---|
| 静态根 | 在俊钦前端目录内规划 `portal/`、`workbench/` 两个独立构建输出与 index、资源清单、登录逻辑。两个 StaticFiles 分别挂载，`/` 转 `/portal/`。Hash 路由或仅本入口回退。对外环境仅部署官网产物，员工页仅可信内网可取 | 官网包不含员工脚本、菜单、测试切换。未知 API、缺失资源与跨目录探测 404，不吞到首页 |
| 老入口与外网 | 迁移旧深链，移除旧父目录整挂，单挂 `/junqin_web/assets/` 供 H5。内网保留 `/wechat_app/`。云端代理仅 `/api/junqin/wecom/`、`/wechat_app/h5/`、`/junqin_web/assets/`，先核 404 再开隧道 | 云端根、官网、旧自动登录、工作台与其余 API 均不可达。完整 H5 用可信网络，官网发布需独立入口 |
| 登录与鉴权 | 两套登录明确 portal_scope=portal 或 workbench。公网入口拒绝缺省 any、工作台 scope 和 demo，服务端复核身份。相同源路径不隔离存储，独立命名空间，必要时分域。外网按方法+路径白名单，仅开放公开读、门户和已鉴权学生能力 | 删除外来 X-User-Id、伪造操作者与内部服务头。X-Service-Key 只允许可信服务路径，内部回调与浏览器分离。旧 token、伪造 role、越班访问失败 |
| 代理 | 复用现有 GET/HEAD/POST/PUT/PATCH/DELETE/OPTIONS，保留完整成员前缀、raw_path、查询串、原始请求体、会话头、Cookie 和重复 Set-Cookie。沿用每请求独立 cookie 容器、去 hop-by-hop / 已解压编码 / 上游 CORS。超时 50 秒，长报告改异步或专项评估 | 未知成员 404/4001，离线 502/5000。验证 JSON、中文查询、文件、预检、双浏览器匿名 Cookie 不串。非幂等请求不可盲重放 |
| 健康与跨域 | probe 当前并发 GET /health、0.8 秒且要求 2xx 和 code=0。为 qimei 单设路径或由其统一顶层。现 CORS 仅 http(s) 的 localhost/127.0.0.1 任意端口带凭据，优先同源，必要时精确列可信源 | 网关自身 code=0 仍可能 upstream=false。核对六项和数据库。拒绝未知 Origin 的凭据跨域，收窄 8002/3/6 的通配配置 |

统一调用 `POST /api/junqin/auth/verify-context`，JSON `{"session_token":"<测试会话>","required_permission":"leave.view","include_profile":true}`，也接受 X-Session-Token，正文优先，网关不允许冲突双值。检查 code=0、valid、authorized **同时**通过，再取 identity、basic_profile、profile_summary、visible_modules、capabilities。有效但越权仍可能返回身份，调用方必须丢弃。`backend/shared/auth_client.py` 仅解决上下文，各服务另查本人、班级、指派、部门。`can_enter_student_center` 只在客户端档案出现。

## §3 基类联调逐字段 Diff

### 3.1 M0-08 通知

证据链为俊钦 `app/clients/notification.py → app/services/integration.py → app/adapters/base.py` 与 `app/adapters/wechat.py`，对照文浩 `main.py:send/trusted`、`schemas/contracts.py:Notice/Target`、`services/notifications.py:enqueue/receipt`。真实模式在业务事务内排队 remote_notify，提交后才发 HTTP。`notify()` 返回本地队列 ID，不能当远端 log_id。

| 线上字段 | 文浩真实要求 | 俊钦现状 → 明日调整 |
|---|---|---|
| 方法、地址、类型 | POST `/api/wenhao/notify/send`，application/json | NOTIFICATION_URL 默认回环 WENHAO_PORT=8004 同路径，已匹配 |
| X-Service-Key | WENHAO_NOTIFY_KEY 或 WENHAO_SERVICE_KEY | _post 只发 Idempotency-Key，普通连接器的可选 Bearer 不适用。给 Settings 新增私有通知凭证，仅此请求注入专用头，缺失 401 |
| idempotency_key | JSON 可选，1–128。省略按指纹和分钟生成，按用户/键/通道去重 | 把队列同一 key 同时写进 JSON，跨分钟保持，重试不重建。相同键不同内容 409 |
| user_id | 必填正整数 | 原样传目标用户 ID，不能传 student_id |
| notification_type | 必填 Code，即 ASCII 字母开头、后接字母数字或 _ 和 -，总长 ≤64 | business 或扫描时 leave_approval / complaint_follow，匹配 |
| title / content | 非模板时两者必填，1–255 / 1–4000，去边空白 | 已 clean，发送前复查非空和长度 |
| template_code / variables | 可选 Code 与默认 {}，Code 键对应字符串或整数 | 当前不发，先用直传文案，缺模板 404，变量/渲染错误 422 |
| related_type / related_id | 可空 Code / 正整数 | 业务表名及行 ID，原样保留并校验 |
| target_url | 可省略，默认 `/api/wenhao/web/`，非 null，≤512，完整匹配 `/[a-zA-Z0-9_/-]*(?:#[a-zA-Z0-9_/-]+)?`，禁双斜线 | 现 `inform` 传 `/wechat_app/h5/?view=leave&id=1001` 等，含查询串会 422，None 也失败。无值删键，联调用 `/workbench/#leave/1001` 等已实现后再启用的路径。原 H5 链接单留企微，或由文浩专门校验允许的 view 与数字 id |
| channels | 默认 ["system"]，1–5 项 system/wechat/wecom/sms/email，兼容单 channel，不可双传 | 真模式已把单值改数组，默认 wechat。先单测 system。已绑定企微且开启时远端只记 system，再独立企微投递，分开去重 |
| priority | normal 默认，high、urgent，urgent 仅 psych_alert | 当前不发。投诉升级若要提级用 high，不透心理详情。额外 JSON 键被禁止 |

成功 HTTP 200，`{"code":0,"message":"ok","data":{"log_id":1,"send_status":"sent","retry_count":0,"deliveries":[{"log_id":1,"channel":"system","send_status":"sent","retry_count":0,"mock":false,"error":null,"next_retry_time":null}]}}` 为示意。顶层 data.log_id 取首条，retry_count 取最大，send_status 为同态 sent/pending/failed，混合为 partial。错误 `{code,message,data:null}`，code 同 HTTP，401 凭证、404 模板、409 幂等、422 校验、500 内部异常。

- 现适配器只拒非 2xx、非零 code、failed 等，pending/partial 会记成功。改为保存每条回执与本地任务关联，只有 sent 且非模拟才能计真送达。pending/partial 由中心继续处理，failed 入对账，4xx 修复后再试。网络不确定才用原键重查或重放，避免两个重试器重复外发。
- 默认静默 22:00–08:00，限频每用户每渠道每小时 10 条，受限延后。外部适配另需 WENHAO_CHANNEL_URL 和对应凭据，失败按 1、5、15 分钟重试。演示先禁真实外发，勿把 system 成功当企微送达。

### 3.2 M3-10 待办独立接线

文浩 `main.py`、`services/reminders.py`，前缀 `/api/wenhao`，JSON 与错误封装同上。俊钦 `app/repositories/reminders.py:remind` 在 false 时更新业务提醒计数后返回，`app/repositories/business.py:finish_todo` 也直接返回。**通知不会自动创建或结束远端待办**。

| 方法 / 路径 / 身份 | JSON 或参数 | data 与接入点 |
|---|---|---|
| POST `/todos`，X-Service-Key 仅 WENHAO_SERVICE_KEY | assignee_id 正整数，todo_type 取 leave_approval / complaint_follow / confirmation / psych_alert / report_remind / custom / reception，related_type、related_id、title 必填。description 默认空 ≤4000，priority 默认 medium 可 low/high/urgent，due_time 可空，target_url 同前 | id、status。业务行超时后排队，三元组 (todo_type,related_type,related_id) 去重，重复返回旧项，不改指派。保存返回 ID |
| PATCH `/todos/{id}`，同通用服务头 | status=pending/in_progress/done/cancelled，assignee_id 可选，confirmed 默认 false | 先拿 preview、previous、requested、assignee_id。确认 true 返回 id、status。升级改派，办结/撤销同步终态。缺任务或 wh_task_info 为 404，终态再改 409 |
| PUT `/rules`，管理者 X-Session-Token | `{"todo_type":"leave_approval","mode":"interval"}`，预览后加 `?confirm=true`。reception 另配 | 先看 preview。种子不含催办规则，需开 rule 对应类型。管理员或白名单经理操作 |
| POST `/reminders/run`，通用或 WENHAO_REMINDER_KEY 服务头 | `{"dry_run":true,"todo_type":"leave_approval"}`，类型可空 | dry_run、task_count、batch_count、log_ids。false 按人和类型合并排队。只有扩展行和启用规则才纳入 |
| GET `/todos/summary`、`/todos`、`/messages`，用户会话 | 列表 offset，待办另支持 closed、overdue | open/overdue/unread、本人任务及已发送站内消息。以此复核，勿只看本地计数 |

建议保留俊钦超时判断与升级，文浩负责后续定时推送。接入前关闭重叠规则，接入后取消同事件重复 inform，明确唯一发送方。对预览和用户确认保留业务凭证，服务密钥不进页面。

### 3.3 M0-04 审计缺口

`feat/junjie:backend/junjie_service/main.py` 只挂 org、report、report_ext。**未实现 M0-04**。以下右栏为拟对齐契约，服务端目前没有这些参数、头或业务响应。按 StarletteHTTPException 处理器及 common.py，预计 POST 只会得到 HTTP 404、`{"code":4001,"message":"接口不存在","data":null}`。`app/clients/audit.py:remote` 将其转为 503/5000，业务回滚。报告 sql_stats 和泽楠 EX-01 均不能充当该接口。

| 俊钦真实发送 / 读取 | 内容与判定 | 俊杰须补、俊钦须验 |
|---|---|---|
| POST AUDIT_URL | 默认回环 JUNJIE_PORT=8005 `/api/junjie/audit/check`，HTTPX JSON，4 秒，未发会话头或服务凭证 | 新增受保护路由，双方约定服务头与事件键，更新客户端再启用。实测模型时延，超过预算阻断，不能超时放行 |
| module_name、operator_id | M4-01 / M4-03 / M3-08，当前 user_id | 复核来源与操作者，严禁前端指定 |
| action_type、target_table | db_write，student_admin_service / student_feedback_ticket / student_score | 表与动作白名单，拒绝越界 |
| primary_model | PRIMARY_MODEL，默认 qwen-plus | 核对真实主模型和别名，不能靠不同字符串冒充独立模型 |
| payload.action、payload.target_id | 业务动作与已有行 ID，新建为 null | 录入脱敏快照。新增行需约定提交后关联或事件追踪，当前 remote 返回 None，link_audit 在真模式不补关联 |
| payload.confirmed_by_human、payload.data | 0/1、clean 后业务对象 | 保留确认语义，日志基表无独立 confirmed_by_human 列，放 payload_snapshot |
| code、message、data.audit_status | code=0 且 HTTP 成功，仅 approved 放行。code=4003 或成功体 rejected → 403/4003 | 写前独立审计并持久化 ai_audit_log，拒绝也留痕。pending、bypassed 不可放行 |
| data.audit_model、audit_reason、audit_log_id | 模型非空且异于 primary_model，日志 ID 非空。rejected 理由清洗后提示 | 成功返回真实可查 ID，检查操作人、快照、模型和状态。字段缺失、同模、其他错误或超时 → 503/5000 |

本地规则先拒风险或非法状态，403/4003 或 409/4001 时未必已调用远端。`MOCK_BASE_SERVICES=true` 时为规则或可选 AUDIT_MOCK_USE_DIFY，本地留痕仅验演示。**该开关同时影响俊钦通知和审计**，先独立直测文浩，再在隔离进程切 false 并重启。其他进程也各自确认配置，不能假设一键覆盖。

## §4 共享 Dify 主路由与跨模块意图

实例 `http://192.168.2.137`。下列远端结果仅引自 12 月 18 日记录，发布版本、应用 Key 存在性和节点绑定须当日重核。DSL 名相对 `dify/<member>/`。旧记录漏列吕庆 M2-04，现分支有文件。俊杰远端有应用也不代表仓内可重建。

### 4.1 应用与入口登记

| Owner / 文件 | 应用输入 → 输出或回调 | 拟挂载点与边界 |
|---|---|---|
| junqin · M0-05_auth_verify_tool.yml | junqin_auth_verify → `/api/junqin/auth/verify-context` | 统一身份工具，非业务对话 |
| junqin · M0-05_pre_auth_router.yml | junqin_main，session_token + query，内部 verify-session，分派学生或企业工具 | 现有正式用户主线。原五应用已发布，仓内模型/工具需重绑 |
| junqin · M4-01_student_workflow.yml、M3-08_enterprise_workflow.yml | junqin_student、junqin_enterprise，权限、队列、槽位、预览状态随会话传递，`/api/junqin/internal/dify/execute` | 请假、工单、成绩及授权审批。保留既有工具协议 |
| junqin · M4-03_complaint_summary_workflow.yml | 无状态投诉 → summary、category | 表单直接摘要，用户核对后提交 |
| zenan · EX-02_profile_extract.yml、EX-04_rule_edit.yml | 文本 text、可选 fields_hint → extraction_result / extraction_model。instruction、rule_json、match_prompt、product_line → edited_rule / summary / model | m1_customer_eval 只试通抽取。完整研判、规则发布需 8002，经理/管理员按权限 |
| zenan · EX-01_audit_review.yml、EX-05_report_polish.yml | 审计多字段含 payload_json、primary_model、audit_model → audit_result / audit_model。brief → reasons / model | 内部复核或润色节点，不给用户直接触发写库。四份 Workflow 模型均需核 deepseek-v4-flash |
| lvqing · M2-04_customer_service_intent_knowledge.yml | M2-客服Agent-意图识别与知识问答，advanced-chat，inputs={}，query → answer、conversation_id，无 HTTP 节点 | m2_customer_service 供访客/潜客，旧实测 200，须过滤思考文本。报名需另接事件接口 |
| lvqing · M0-06_model_fallback.yml | 模型降级基类，advanced-chat，query → answer | 供内部调用。旧测 deepseek-flash 不存在报 400，修主备并验证故障路径 |
| wenhao · M0-08_notification_center.yml、M3-10_todo_reminder.yml | Workflow，payload_json 含幂等键 → notify/send。mode=preview/dispatch、todo_type=all 或选定类型 → reminders/run。输出 status、result_json | 服务工具。m3_todo_center 的“查我的待办”走用户 GET，不能拿调度 Workflow 当个人列表 |
| wenhao · M2-13_channel_reception.yml、quality_codex/M2-12_quality_review.yml | advanced-chat，channel + 签名 ticket → chatflow/turns。质检 Workflow，transcript → advice，qwen-plus | 转人工与离线质检拆分，前三个 HTTP 图不依赖 LLM。FAQ / RAG 由服务提供 |
| junjie · 仅 .gitkeep | 旧记录 M3-04 / 07 无 Key，M5-01 / 03 有 Key 但要求 date_range、sql_stats 和 customers_json / reports_json | m3_daily_report 暂缺录入链。m5_smart_report 先由 8005 用授权数据组装字符串输入，禁止直接喂问句、空 JSON 或浏览器原始明细 |
| qimei · qimei_assistant.yml | 根 DSL 与服务内同名图均为 advanced-chat，可选 student_id/student_name，固定 QIMEI_API_TOKEN Bearer → `/api/qimei/chat/messages`，content → reply/intent/risk | m4_student_care 暂停。旧远端要求 binding_code，回调 `/api/qimei/chat/dify/messages`，200 仍提示无效。严禁多学生共用演示 Bearer |

### 4.2 挂载顺序与会前签收

1. 官网只进 `POST /api/junqin/portal/chat`。无会话或 prospect 走 M2，已验证 student 进主路由，员工走工作台 `/api/junqin/dify/chat`。正式主路由在 verify-session 之后按身份、权限、意图白名单新增分派。现有 allowed_actions 只含俊钦动作，新增意图和数据范围必须由业务服务端同步授权。规则先行，低置信写意图（<0.75）先澄清，主意图立即处理，副意图入 intent_queue，回复“继续”再复核。active_slot 三轮不齐回表单，敏感写操作预览、确认、审计。
2. 本人服务封装多字段调用和回执，Chat 调 `/v1/chat-messages`，Workflow 调 `/v1/workflows/run` 并检查 data.status=succeeded、outputs。按应用和用户隔离 conversation_id。企微 `config/wecom_portal.json` 除主线外默认关闭。`tmp/wecom_portal_overrides.json` 只作本机覆盖，`WECOM_FLOW_KEYS` 只在私有环境。单字段 Workflow 桥不能替代绑定、授权或统计装配。未挂载时隐藏入口，保留已支持的规则降级，禁止宣称远端成功。
3. 在共享主机容器内 `host.docker.internal:8000` 指向 Docker 宿主，跨机改 `http://<业务网关内网地址>:8000`。按节点核验 DNS、网关绑定、可信防火墙和 SSRF 白名单，只允许指定目标。保留旧发布版本与工具绑定，验失败回退该图，不更改他人应用。

| 会前责任人 | 可勾选交回项（凭据仅报已配置，不报值） |
|---|---|
| 俊钦 | □ DIFY_BASE_URL 用实例根，客户端自行追加 /v1。核 DIFY_API_KEY_JUNQIN、DIFY_SUMMARY_API_KEY、DIFY_TIMEOUT、WECOM_FLOW_KEYS。复绑三个工具及 deepseek-v4-flash。复验 verify-context、verify-session、execute、失效及越权空输出 |
| 泽楠 | □ 核 DIFY_API_KEY_ZENAN 及 _EXTRACT、_RULE_EDIT、_REPORT_POLISH 后缀，确认主审异模。将 operator 信息接 verify-context，补 8002 规则引擎和安全摘要 |
| 吕庆 | □ DIFY_API_BASE_URL 含 /v1，核 DIFY_APP_API_KEY、DIFY_M2_CHATFLOW_API_KEY、知识库与供应商模型（含 deepseek-v4.1-flash、deepseek-v4-flash）。验证断主模型降级、无思考块外泄及多意图 |
| 文浩 | □ 补 M0-08、M3-10、M2-13 应用 Key，分别配置 WENHAO_NOTIFY_KEY、WENHAO_REMINDER_KEY、WENHAO_CHATFLOW_KEY 回调凭据，另核 WENHAO_TURN_SECRET、质检模型。模块 DIFY_BASE_URL **含 /v1**，与俊钦分进程设置。补 kb/rag_md 原文，内部指南不得进对客库 |
| 俊杰 | □ 补 M0-04、口述日报和入职指引接口状态，导出实际应用到 `dify/junjie/*.yml`，补各卡 0–9 使用说明、M3 Key、M5 样例、报告权限和审计证据。缺项继续关闭 |
| 齐镁 | □ 补服务模块并重新导出发布图，配 QIMEI_API_BASE。核 `/chat/dify/bindings` 签发与 `/chat/dify/messages` 的 Authorization、binding_code、dify_user、conversation_id、content、language。用 verify-context 绑定、换号撤销、防重放。该码与官网学籍激活码不能互换 |

## §5 明日合并执行顺序（5 步走）

每步登记负责人、分支短哈希、时间、脱敏证据与结论。某步失败，隔离受影响链路，其他只读验证可继续。保留合流前的可用构建、配置和数据库快照，禁止向共享库试跑恢复脚本。

### ① SQL 汇总 · 六位 Owner 签字

- [ ] 对照 §1 固定来源，尤其核对俊钦未提交部分与泽楠新版。各自提 PR，公共变更另审。在**独立空 MySQL 实例**执行，脚本写死 USE education_service，换客户端默认库不能隔离。禁止在既有环境重跑 docs 组。
- [ ] 仓库根运行 `mysql --default-character-set=utf8mb4 -u <测试用户> -p`（替换占位符）。MySQL 客户端依次 `source sql/base_sql`、`source sql/base_seed`，再按俊钦、泽楠、吕庆、文浩、俊杰、齐镁依次 source 已签收的 DDL，最后同序执行已批准 seed。逐文件看警告，排除 §1 禁跑文件。旧库对照列与索引只补缺失项，DDL 非整批可回滚。
- [ ] 下列只读 SQL 核对基线与增量。基线 35 表，用户 70、学籍 45、角色 5、意图 24。增量后 prospect 仅一条，物理外键始终 0。重放获批的幂等种子，按业务键复核行数及内容，不重放 ALTER。差异不清换回原隔离实例。

```sql
SELECT DATABASE(), COUNT(*) AS tables_found FROM information_schema.tables
WHERE table_schema=DATABASE() AND table_type='BASE TABLE';
SELECT COUNT(*) AS fk_count FROM information_schema.table_constraints
WHERE table_schema=DATABASE() AND constraint_type='FOREIGN KEY';
SELECT table_name,column_name,column_type,extra FROM information_schema.columns
WHERE table_schema=DATABASE() ORDER BY table_name,ordinal_position;
SELECT table_name,index_name,GROUP_CONCAT(column_name ORDER BY seq_in_index) AS cols
FROM information_schema.statistics WHERE table_schema=DATABASE() GROUP BY table_name,index_name;
SELECT role_code,COUNT(*) FROM sys_role GROUP BY role_code;
SELECT (SELECT COUNT(*) FROM sys_user) users_n,(SELECT COUNT(*) FROM student_info) students_n,
       (SELECT COUNT(*) FROM intent_config) intents_n;
SELECT COUNT(*) AS orphan_n FROM student_info i LEFT JOIN sys_user u ON u.id=i.user_id
WHERE u.id IS NULL;
```

### ② 网关隔离 · 俊钦

- [ ] 先完成双入口独立资源与 API 白名单，网关使用 `python backend/gateway/main.py`。本机自检后才在可信网内设置 GATEWAY_HOST 允许 Dify 回调。验 `/` 重定向、双入口各自标记、未知成员 404、未启动成员 502、旧入口不可绕过。失败恢复旧内网构建，保持外部入口关闭。

### ③ 六服务启动与基类真实联调 · 各 Owner 到场

- [ ] 按 §2 启动。先验 8001、8004、8005，再启 8002、8003、8006。补件前记录阻塞，不能用 Mock 冒绿。以下 PowerShell 只读，不打印令牌。

```powershell
$g = 'http://127.0.0.1:8000'
8001..8006 | ForEach-Object {
    $path = if ($_ -eq 8006) { '/api/qimei/health' } else { '/health' }
    try {
        $r = Invoke-RestMethod "http://127.0.0.1:$_$path" -TimeoutSec 5
        [pscustomobject]@{Port=$_; Code=$r.code; Service=$r.data.service}
    } catch { Write-Warning "探针失败 $($_.Exception.Message)" }
}
(Invoke-RestMethod "$g/health").data.upstreams
(Invoke-RestMethod "$g/api/lvqing/health").data
(Invoke-RestMethod 'http://127.0.0.1:8005/openapi.json').paths.PSObject.Properties.Name -contains '/api/junjie/audit/check'
```

- [ ] 六项 true 后验证真实数据源与同一登录会话。用 M0-05 §3.1 流程测试有效、过期、学生审批越权。文浩单测下例只在隔离库、已授权测试收件人上执行，变量来自私有进程环境。隔分钟重复**同一请求体**，核同一 log_id。另测去头 401、含查询串 422、同键改内容 409。

```powershell
$headers = @{'X-Service-Key'=$env:WENHAO_NOTIFY_KEY}
$notice = @{ user_id=1; notification_type='business'; title='Receipt test'
    content='Internal test'; channels=@('system'); target_url='/api/wenhao/web/'
    idempotency_key=[guid]::NewGuid().ToString('N') } | ConvertTo-Json
Invoke-RestMethod "$g/api/wenhao/notify/send" -Method Post -Headers $headers -ContentType 'application/json' -Body $notice
```

- [ ] 审计路由补齐后用隔离业务单跑同模、拒绝、缺日志、超时、批准五例，前四例业务版本不变。切 `MOCK_BASE_SERVICES=false` 重启相关服务，走预览→确认→独立审计→写入→提交后通知→待办预览/办结。核查日志 ID、队列、收件人和终态。失败冻结写入口并保留原键，Mock 仅回独立演示环境。

**现场复核卡**　先由负责老师在隔离库确认样本存在且仍待审。下例只读，沿用本节的 $g。先用学生登录得到的会话作为当前进程变量 TEST_STUDENT_SESSION，运行后移除该变量。预期第一项通过，第二项为有效但未授权。再用过期会话复跑，两项都应无效。不得把实际值写入脚本或会议记录。

```powershell
if (-not $env:TEST_STUDENT_SESSION) { throw '缺少本次测试会话' }
$studentHeaders = @{'X-Session-Token'=$env:TEST_STUDENT_SESSION}
foreach ($permission in 'leave.view','leave.approve') {
    $body = @{required_permission=$permission; include_profile=$false} | ConvertTo-Json
    $result = Invoke-RestMethod "$g/api/junqin/auth/verify-context" -Method Post -Headers $studentHeaders -ContentType 'application/json' -Body $body
    [pscustomobject]@{Permission=$permission; Code=$result.code; Valid=$result.data.valid; Authorized=$result.data.authorized}
}
Remove-Variable studentHeaders, result
Remove-Item Env:TEST_STUDENT_SESSION
```

| 责任人 / 场景 | 隔离输入与对照 | 必须留下的脱敏证据 |
|---|---|---|
| 俊钦、俊杰 / 老师审批 | 账号 3 对行政单 1001，先读取最新 version。POST `/api/junqin/leave/requests/1001/preview`，传 version、status=approved、approval_comment。明确确认后才 POST 同单 `/approve`，同字段加 preview_token | 取消时仍 pending。失败例每次重取预览，故障由审计方在隔离环境注入。成功例最后执行，状态 approved、版本仅加一次，日志的 target_id=1001，审计模型与真实主模型不同 |
| 俊钦、文浩 / 催办 | 在审批前用独立超时单，先执行受保护的 POST `/api/junqin/scheduler/scan`。接线后以真实业务关联 ID 验证 POST /todos 重放、PATCH 预览/确认与 POST /reminders/run 的 dry_run | 无规则先验零任务，启用规则并满足到期条件后比对 task_count、batch_count。重复登记不增加待办，办结后不再推送。未接线时标记缺失 |

### ④ Dify 主路由挂载 · 俊钦协调各应用 Owner

- [ ] 逐一执行 §4 会签。先发布工具再绑定主图，依次跑游客问课程、潜客学费加报名、学生请假加成绩后“继续”、员工查待审、经理查报告。每轮对照身份、实际被调应用、回调状态、脱敏结果与副意图。`source=local_rule`、空统计或无效绑定提示均不通过。失败只撤对应挂载。

### ⑤ 统一新 UI 与端到端验收 · 全员

- [ ] 按[简报 §6](2026-12-19-dual-web-ui-brief.md)在两种视口跑访客与六角色，附无敏感信息的截图、请求状态、审计和通知关联 ID。确认手动进入学生中心、员工官网拦截、无权 DOM 数为 0。云端代理另验白名单。未通过的面板不随构建上线。
- [ ] 各 Owner 更新对应使用说明与回归结果，复核变更路径、个人配置和凭据未入库。按团队流程同步 dev 并经 PR 审核，全链门禁未过只记录分段通过。
