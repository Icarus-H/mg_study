-- 文浩模块独立测试数据，仅供已安装增量表的测试库使用。保留已有配置和数据。
USE `education_service`;
SET NAMES utf8mb4;

INSERT IGNORE INTO wh_setting (id,name,value,updated_by) VALUES
(810001,'mutex','{}',0),
(810002,'quality','{"reviewer":1,"sample":5,"days":90}',1),
(810003,'reception','{"agents":[1],"seconds":30,"repeats":2,"channels":["system"]}',1);

INSERT IGNORE INTO todo_item (id,assignee_id,todo_type,title,status,related_type,related_id) VALUES
(810001,1,'custom','示例质检记录','done','quality',810001);
INSERT IGNORE INTO wh_task_info (id,todo_id,business_key,kind,daily_count) VALUES
(810001,810001,SHA2('wh_demo_task',256),'custom',1);
INSERT IGNORE INTO wh_task_history (id,todo_id,assignee_id,action,log_ids) VALUES
(810001,810001,1,'done','[810001]');
INSERT IGNORE INTO notification_log (id,user_id,notification_type,title,content,channel,status,send_time) VALUES
(810001,1,'quality','示例质检记录','模拟质检已完成','system','sent','2026-12-18 09:00:00');
INSERT IGNORE INTO wh_delivery (id,log_id,event_key,fingerprint,simulated) VALUES
(810001,810001,SHA2('wh_demo_delivery',256),SHA2('wh_demo_content',256),1);
INSERT IGNORE INTO chat_session (id,session_id,visitor_name,status,last_message_time,close_time) VALUES
(810001,'wh_demo_closed_01','模拟访客','closed','2026-12-18 09:00:00','2026-12-18 09:01:00'),
(810002,'wh_demo_wait_02','模拟接待','active',CURRENT_TIMESTAMP,NULL);
INSERT IGNORE INTO chat_message (id,session_id,role,content) VALUES
(810001,'wh_demo_closed_01','user','咨询德国项目'),
(810002,'wh_demo_wait_02','user','请转人工');
INSERT IGNORE INTO wh_quality_session (id,session_id,channel,stars,reasons,stage,owner) VALUES
(810001,'wh_demo_closed_01','wechat',5,'["模拟抽检"]','done',1),
(810002,'wh_demo_wait_02','mini',NULL,'[]','none',NULL);
INSERT IGNORE INTO wh_quality_evidence (id,message_id,session_id,event_id,source) VALUES
(810001,810001,'wh_demo_closed_01','wh_demo_001','user'),
(810002,810002,'wh_demo_wait_02','wh_demo_002','user');
INSERT IGNORE INTO wh_quality_annotation (id,session_id,message_id,operator_id,action,category,note) VALUES
(810001,'wh_demo_closed_01',810001,1,'finish','人工复核','示例记录');
INSERT IGNORE INTO faq_item (id,category,question,answer,keywords,status) VALUES
(810001,'模拟问答','测试问题','测试答复','[]',0);
INSERT IGNORE INTO wh_faq_revision (id,faq_id,version,editor,value) VALUES
(810001,810001,1,1,'{"question":"测试问题","answer":"测试答复","status":false}');
INSERT IGNORE INTO todo_item (id,assignee_id,todo_type,title,status,related_type,related_id) VALUES
(810002,1,'custom','模拟人工接待','pending','reception',810002);
INSERT IGNORE INTO wh_task_info (id,todo_id,business_key,kind,target_url) VALUES
(810002,810002,SHA2('wh_demo_wait',256),'reception','/api/wenhao/web/#reception');
INSERT IGNORE INTO wh_reception (id,sid,agent,todo,phase) VALUES
(810002,'wh_demo_wait_02',1,810002,'waiting');
