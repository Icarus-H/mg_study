-- 俊钦演示数据，按 sql/base_sql -> sql/base_seed -> sql/junqin_ddl.sql -> sql/junqin_seed.sql 执行。
-- 时间均为北京时间（Asia/Shanghai）。student_info.id=1 对应 sys_user.id=5，班主任 teacher_lin 的账号 ID 为 3。
-- 按 sql/readme.md 第 5 节，登录密码由应用初始化脚本设置真实哈希，本文件不写占位密码、不覆盖 sys_user。
-- 短信、会话与同步日志由业务生成。重放仅补缺失记录，不重置已有进度或故障配置。
USE education_service;
SET NAMES utf8mb4;

INSERT IGNORE INTO sys_role (role_code, role_name, description, status)
VALUES ('prospect', '注册潜客', '官网注册潜在客户，激活学籍后转为正式学生', 1);

INSERT IGNORE INTO integration_connector_config
    (id, connector_code, connector_name, create_time, update_time)
VALUES
    (1, 'crm',       '客户管理',   '2026-12-01 09:00:00', '2026-12-01 09:00:00'),
    (2, 'academic',  '教务系统',   '2026-12-01 09:00:00', '2026-12-01 09:00:00'),
    (3, 'oa',        '办公审批',   '2026-12-01 09:00:00', '2026-12-01 09:00:00'),
    (4, 'wechat_mp', '微信公众号', '2026-12-01 09:00:00', '2026-12-01 09:00:00'),
    (5, 'sms_email', '短信与邮件', '2026-12-01 09:00:00', '2026-12-01 09:00:00');

-- 基线 ID 为 1–80。分别演示待审批、已批准和已驳回。
INSERT IGNORE INTO student_admin_service
    (id, student_id, service_type, leave_type, start_time, end_time, reason, status,
     approver_id, approval_time, approval_comment, idempotency_key, create_time, update_time)
VALUES
    (1001, 1, 'leave', 'personal', '2026-12-21 09:00:00', '2026-12-21 16:00:00',
     '前往签证中心采集指纹', 'pending', 3, NULL, NULL, 'jq-leave-1',
     '2026-12-16 09:00:00', '2026-12-16 09:00:00'),
    (1002, 1, 'leave', 'sick', '2026-12-17 09:00:00', '2026-12-17 17:00:00',
     '校医院复诊', 'approved', 3, '2026-12-16 10:00:00', '返校后请及时销假', 'jq-leave-2',
     '2026-12-15 09:00:00', '2026-12-16 10:00:00'),
    (1003, 1, 'leave', 'personal', '2026-12-13 09:00:00', '2026-12-14 16:00:00',
     '参加校外社团活动', 'rejected', 3, '2026-12-12 10:00:00', '与考试冲突，请调整时间', 'jq-leave-3',
     '2026-12-11 09:00:00', '2026-12-12 10:00:00');

-- 基线 ID 为 1–50。处理期限按创建后 48 小时计算。
INSERT IGNORE INTO student_feedback_ticket
    (id, student_id, ticket_type, title, category, content, detail, summary_source, attachment_urls,
     status, assignee_id, due_time, solution, resolved_time, is_notified, idempotency_key, create_time, update_time)
VALUES
    (1001, 1, 'complaint', '签证进度查询', '签证办理', '签证材料已递交，尚未收到回执',
     '签证材料已递交一周，请协助核实回执进度。', 'local_rule', '[]',
     'pending', 3, '2026-12-17 09:00:00', NULL, NULL, 0, 'jq-ticket-1',
     '2026-12-15 09:00:00', '2026-12-15 09:00:00'),
    (1002, 1, 'consult', '宿舍入住安排', '生活服务', '需要确认提前入住时间',
     '航班提前抵达，能否提前办理入住？', 'local_rule', '[]',
     'resolved', 3, '2026-12-14 09:00:00', '宿舍已确认可提前办理入住。',
     '2026-12-13 10:00:00', 1, 'jq-ticket-2', '2026-12-12 09:00:00', '2026-12-13 10:00:00');

-- 基线 ID 为 1–200。两门课均避开已有的学生、课程、学期组合。
INSERT IGNORE INTO student_score
    (id, student_id, course_name, score, semester, credit, recorded_by, remark, idempotency_key, create_time, update_time)
VALUES
    (1001, 1, '学术英语', 88.00, '2026-2027-1', 3.0, 3, '期中成绩', 'jq-score-1',
     '2026-12-16 14:00:00', '2026-12-16 14:00:00'),
    (1002, 1, '商业统计', 92.00, '2026-2027-1', 4.0, 3, '期中成绩', 'jq-score-2',
     '2026-12-16 14:05:00', '2026-12-16 14:05:00');
