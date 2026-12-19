-- 前置条件：团队 db_init.sql、db_seed.sql 及 01_junqin_patch.sql。
-- init_db.py 单独处理演示密码。重跑保留已处理的业务记录及连接器配置。
SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci;
START TRANSACTION;

INSERT IGNORE INTO sys_role (role_code, role_name, description, status)
VALUES ('prospect', '注册潜客', '官网注册潜在客户，激活学籍后转为正式学生', 1);

UPDATE sys_user SET phone=contact_info
WHERE (phone IS NULL OR phone='') AND contact_info REGEXP '^1[3-9][0-9]{9}$';

SET @jq_sid=(SELECT i.id FROM student_info i JOIN sys_user u ON u.id=i.user_id
             WHERE u.username='stu_zhangmingyu');
SET @jq_teacher=(SELECT id FROM sys_user WHERE username='teacher_lin');

INSERT INTO student_admin_service
(student_id, service_type, leave_type, start_time, end_time, reason, status, approver_id,
 create_time, approval_time, approval_comment, idempotency_key)
SELECT @jq_sid, 'leave', d.kind, d.starts, d.ends, d.reason, d.status, @jq_teacher,
       d.created, d.approved, d.comment_text, d.demo_key
FROM (
    SELECT 'personal' kind, CURDATE()+INTERVAL 3 DAY+INTERVAL 9 HOUR starts,
           CURDATE()+INTERVAL 3 DAY+INTERVAL 16 HOUR ends, '前往签证中心采集指纹' reason,
           'pending' status, NOW()-INTERVAL 2 DAY created, NULL approved, NULL comment_text, 'jq-leave-1' demo_key
    UNION ALL
    SELECT 'sick', CURDATE()-INTERVAL 1 DAY+INTERVAL 9 HOUR, CURDATE()-INTERVAL 1 DAY+INTERVAL 17 HOUR,
           '校医院复诊', 'approved', NOW()-INTERVAL 3 DAY, NOW()-INTERVAL 2 DAY, '请注意休息，返校后及时销假', 'jq-leave-2'
    UNION ALL
    SELECT 'personal', CURDATE()-INTERVAL 5 DAY, CURDATE()-INTERVAL 4 DAY,
           '参加校外社团活动', 'rejected', NOW()-INTERVAL 7 DAY, NOW()-INTERVAL 6 DAY, '与期中考试冲突，请调整时间', 'jq-leave-3'
) d LEFT JOIN student_admin_service a ON a.idempotency_key=d.demo_key
WHERE a.id IS NULL;

INSERT INTO student_feedback_ticket
(student_id, title, category, content, detail, summary_source, status, assignee_id,
 create_time, due_time, solution, resolved_time, is_notified, idempotency_key)
SELECT @jq_sid, d.title, d.category, d.content, d.detail, 'local_rule', d.status, @jq_teacher,
       d.created, d.due, d.solution, d.resolved, d.notified, d.demo_key
FROM (
    SELECT '签证进度查询' title, '签证办理' category, '签证材料已递交，尚未收到回执' content,
           '签证材料已递交一周，尚未收到回执，请协助核实。' detail, 'pending' status,
           NOW()-INTERVAL 3 DAY created, NOW()-INTERVAL 1 DAY due, NULL solution,
           NULL resolved, 0 notified, 'jq-ticket-1' demo_key
    UNION ALL
    SELECT '宿舍入住安排', '生活服务', '需要确认提前入住时间', '航班提前抵达，能否提前办理入住？', 'resolved',
           NOW()-INTERVAL 6 DAY, NOW()-INTERVAL 4 DAY, '已与宿舍确认，可凭护照提前办理入住。',
           NOW()-INTERVAL 5 DAY, 1, 'jq-ticket-2'
) d LEFT JOIN student_feedback_ticket t ON t.idempotency_key=d.demo_key
WHERE t.id IS NULL;

INSERT INTO student_score (student_id, course_name, score, semester, credit, recorded_by, idempotency_key)
SELECT @jq_sid, d.course, d.score, '2026-2027-1', d.credit, @jq_teacher, d.demo_key
FROM (
    SELECT '学术英语' course, 88 score, 3 credit, 'jq-score-1' demo_key
    UNION ALL SELECT '商业统计', 92, 4, 'jq-score-2'
) d LEFT JOIN student_score s ON s.idempotency_key=d.demo_key
    OR (s.student_id=@jq_sid AND s.course_name=d.course AND s.semester='2026-2027-1')
WHERE s.id IS NULL;

INSERT INTO integration_connector_config (connector_code, connector_name)
SELECT d.code, d.name FROM (
    SELECT 'crm' code, '客户管理' name
    UNION ALL SELECT 'academic', '教务系统'
    UNION ALL SELECT 'oa', '办公审批'
    UNION ALL SELECT 'wechat_mp', '微信公众号'
    UNION ALL SELECT 'sms_email', '短信与邮件'
) d LEFT JOIN integration_connector_config c ON c.connector_code=d.code
WHERE c.id IS NULL;

COMMIT;
