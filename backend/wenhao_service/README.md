# 文浩 · 接待、知识、质检与消息待办

统一入口提供 M0-08 通知、M3-10 待办、M2-02/07/08 知识检索、M2-12 会话质检、M2-13 多渠道咨询。原有子模块目录保留，启动一个进程即可。详见 [质检规则](quality_codex/README.md)、[微信接入](../../frontend/wenhao_web/wechat/README.md)、[Dify 前置检查与知识库文件清单](../../dify/wenhao/preflight/README.md)。

## 本机演示

先确认本地已有文浩维护的 kb 目录。知识库原文、数据库和密钥均与代码分开管理。新工作区需要先按前置清单放入资料。

在仓库根目录执行。Python 3.11+，当前工作区已创建模块专用的 3.12 虚拟环境，已有环境时跳过前两行。

~~~powershell
python -m venv backend/wenhao_service/.venv
backend/wenhao_service/.venv/Scripts/python.exe -m pip install -r backend/wenhao_service/requirements-dev.txt
Set-Location backend
wenhao_service/.venv/Scripts/python.exe -m wenhao_service --demo
~~~

打开 [工作台](http://127.0.0.1:8004/api/wenhao/web/)，输入演示会话标识 `mock_admin`。演示数据保存在本模块被 Git 忽略的 `tmp/suite.db`，仅首次启动生成。切换 `mock_teacher` 可检查不同用户的数据隔离。用浏览器移动视图体验手机端。服务仅监听本机，手机真机请经受控的开发网关访问，勿将模拟服务公开到互联网。

1. 在“提醒策略”选“信息确认”，设为间隔提醒，首次 0 分钟、间隔 1 分钟，选择站内和企业微信。检查工作日、每日次数和全局免打扰设置，预览后保存。
2. 在“预览本次推送”检查本轮命中数量。已入队、达到上限或尚未到期的事项不会重复入队。调度器每分钟运行，页面也可手动刷新。
3. 查“发送记录”与“站内消息”。外部渠道演示记录标为模拟，站内消息真实写入本地收件箱。查看消息后待办仍在。
4. 在“我的待办”打开演示事项，选择“模拟业务办结”并确认。在“已结束”查看处理历史。此入口仅在 --demo 注册，正式环境请在源业务页面完成操作。

5. 打开 [客户咨询](http://127.0.0.1:8004/api/wenhao/web/quality_codex/chat.html)，新建会话，发送“公司简称什么？”或“德国公立大学学费政策”，核对来源。选择转人工，在员工接待台接入并回复。结束会话后给两星，检查质检台和待办。
6. 在知识管理中试问、修改或停用 FAQ。预览后确认生效，保留历史版本。检索限制在有版本记录的人工问答及有效期内的公开文档。

## 接入项目

读取根目录 .env，模块目录 .env 同名项优先。不要提交任何实际密钥。演示启动强制启用 Mock 并禁用自动调用 Dify。

| 配置 | 用途 |
|---|---|
| DB_DSN | 项目 MySQL 8 education_service 的 SQLAlchemy mysql+pymysql 连接串，字符集 utf8mb4 |
| WENHAO_SERVICE_KEY | 业务服务专用的随机密钥，允许登记、更新待办以及发通知和调度。只交给可信后端 |
| WENHAO_NOTIFY_KEY、WENHAO_REMINDER_KEY | 两个不同的随机密钥，分别只可发通知、执行待办扫描。与 Dify 对应环境变量一致 |
| MOCK_BASE_SERVICES | 正式环境设为 false，联调无真实外部服务时设 true，启用共享演示身份和外部渠道模拟回执 |
| JUNQIN_PORT、WENHAO_PORT | 统一鉴权与本服务端口，默认 8001、8004 |
| WENHAO_MANAGER_IDS | 可选，逗号分隔的 manager 用户 ID，明确授权其管理全局策略并查看全局投递记录。admin、ops 默认拥有该权限 |
| WENHAO_CHANNEL_URL、WENHAO_CHANNEL_KEY | M0-05 渠道适配接口地址和服务密钥，未配置时外部发送进入失败重试 |
| DIFY_BASE_URL、DIFY_WENHAO_REMINDER_API_KEY | 可选，前者含 /v1，后者为已发布 M3-10 应用的 API Key，见 [工作流说明](../../dify/wenhao/通知与待办.md) |
| WENHAO_AUDIENCES | 可选，服务端 JSON，例如 {"group/support":[1,4]}，也支持 role/ 和 department/ 前缀。可信后端 POST /notify/batches 可传 audience 或 user_ids，并传标题、正文、notification_type、channels 和 idempotency_key |
| WENHAO_KNOWLEDGE_KEY、WENHAO_CHAT_KEY | 只读检索和可信客服回调分别授权，参见前置清单 |
| WENHAO_AGENT_URL、WENHAO_AGENT_KEY、WENHAO_AUDIT_URL | 可选的生成式客服适配器及独立审计服务配置，见质检规则 |

### MySQL 8 安装

按团队顺序在新库执行 base_sql → base_seed（仅测试）→ [wenhao_ddl.sql](../../sql/wenhao_ddl.sql) → [wenhao_seed.sql](../../sql/wenhao_seed.sql)（仅测试）。已有基础库直接核对后应用增量。测试种子引用模拟账号 1，预留示例编号 810001 至 810003，仅用于独立测试库。生产库跳过两份 seed。增量 SQL 按仓库根 [sql/readme.md](../../sql/readme.md) 规范存放在根 `sql/` 目录，不改团队基础脚本。九张扩展表使用 wh_ 前缀，依赖 faq_item、chat_session、chat_message、todo_item、notification_log。可在客户端执行以下只读核对。

~~~sql
SELECT table_name, table_collation FROM information_schema.tables
WHERE table_schema='education_service' AND LEFT(table_name,3)='wh_';
~~~

若存在旧版同名表，先对照字段与唯一索引。CREATE TABLE IF NOT EXISTS 不会升级已有表。以下命令在 backend 目录执行，--install 检查结构、初始化互斥记录并导入缺失的标准问答。首次启动后管理员先到质检设置保存负责人、留存天数，再到接待台配置接待名单、超时和主管，最后开放客户入口。未配置质检负责人时新会话会被拒绝。

~~~powershell
wenhao_service/.venv/Scripts/python.exe -m wenhao_service --install
wenhao_service/.venv/Scripts/python.exe -m wenhao_service
~~~

网关已转发 /api/wenhao/*，可访问 [网关工作台](http://127.0.0.1:8000/api/wenhao/web/) 或 [本地 OpenAPI](http://127.0.0.1:8004/docs)。前端用共享登录系统的 X-Session-Token，当前提供手动填写会话令牌的独立入口，令牌限当前浏览器标签页。员工身份由 shared.auth_client 校验。所有个人查询按当前用户限定。授权管理者可以设置全局策略，尚无部门级权限。

## 业务接入约定

前缀 /api/wenhao。所有 POST、PUT、PATCH 请求使用 application/json。业务后台通过 X-Service-Key 调用，前端不可持有服务密钥。调用方负责确定接收人、业务状态和触发条件，必须在业务成功提交后同步。AI 发起的业务写入需由源系统先完成人工确认与独立审计，不能将此服务的密钥交给模型。两份工作流只做确定性处理。

### 即时通知

POST /notify/send

~~~json
{"user_id":3,"notification_type":"leave_approval","title":"有一条请假申请","content":"请查看申请详情","channels":["system","wecom"],"related_type":"student_admin_service","related_id":101,"target_url":"/leave/detail/101","idempotency_key":"leave_101_created"}
~~~

示例路径请替换为网关可达的真实业务路由。仅支持站内相对路径和锚点。支持单渠道 channel，或 channels 数组。模板可传 template_code 和 variables 替代 title、content。变量形如 {count}。通知内容只传最小必要信息，避免传入学生隐私。用户、事件键、渠道共同去重，重试请复用相同键和参数。未传键时只在同一自然分钟内对相同载荷去重。相同事件使用不同渠道可能创建新的投递。

code=0 表示请求已处理，检查 data.send_status 和 deliveries 中每个渠道的 sent、pending、failed 以及 mock 标志。部分状态不同返回 partial。sent 表示站内写入成功或适配器确认接收，阅读状态单独记录。全局静默默认 22:00 至 08:00，单用户每个渠道默认每小时 10 条。仅可信方的 psych_alert 且 priority=urgent 可跳过这两项限制。外部渠道通过 M0-05 转发，POST 包含 channel、user_id、title、content、target_url、notification_type，使用 X-Service-Key 和 Idempotency-Key。适配器需按该键去重，并返回 code=0、data.send_status=sent。失败通道第 1、5、15 分钟间隔重试共三次，最终失败后可由管理员补发。

### 待办生命周期

POST /todos，登记一条待办，记录返回的 data.id。用 todo_type、related_type、related_id 去重。同一业务多轮审批需要对每轮使用独立的业务步骤 ID。仅通过该接口登记的事项拥有规则元数据并参与催办。首次即时通知由源模块按需另调 /notify/send。

~~~json
{"assignee_id":3,"todo_type":"confirmation","related_type":"admission_step","related_id":101,"title":"入学材料清单待确认","due_time":"2026-12-25T15:00:00+08:00","target_url":"/admission/101"}
~~~

PATCH /todos/{id} 先传 `{"status":"done"}` 获取预览，再由已经获得用户确认的业务后端传 `{"status":"done","confirmed":true}`。支持 pending、in_progress、done、cancelled。转交时附 assignee_id。办结、取消后不可重新打开。处理、撤回、改派均需要源系统同步，源系统漏报时待办无法自行判断真实状态。

### 推送规则

每类一条可编辑策略，正式库初始无策略。每天固定时间、从创建后按间隔、从截止前后按间隔三选一。按北京时间运行，工作日指周一至周五。固定时间在当日错过后可补扫，只覆盖时间点前已创建的事项。两端静默时间相同表示关闭对应限制。按接收人和类型汇总，次数按每项每天入队批次计算。发送前复核处理状态和当前负责人，跨日的过期待办汇总会停止发送。POST /reminders/run 默认 dry_run=true，执行时传 false。返回 task_count、batch_count 和 log_ids，入队后由同一个通知中心投递。工作台的“预览本次推送”使用登录态的 /rules/run，执行前会重新核验。

此版本优先保证去重，MySQL 同一锁行串行化写操作，每轮最多投递 50 条，外部请求等待期间也占用写锁。适用于小规模联调。大批量上线前应压测并按用户拆分锁、队列和发送进程。跨进程崩溃重试依赖外部适配器按事件键去重。组织树和外部消息渠道需通过团队适配器联调。

## 验证

在 backend 目录执行。pytest 使用独立临时 SQLite、模拟时间和替身渠道，包含两份 DSL 的图结构、代码节点和 FastAPI 请求往返。不会访问线上 Dify 或业务库。

~~~powershell
wenhao_service/.venv/Scripts/python.exe -m pytest wenhao_service/tests wenhao_service/quality_codex -q -p no:cacheprovider
wenhao_service/.venv/Scripts/ruff.exe check wenhao_service
~~~
