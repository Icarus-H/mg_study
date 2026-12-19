# 文浩 · M2-12 会话管理与质检

## 本机演示

从仓库根目录运行以下命令。沿用文浩服务的 Python 3.11+ 环境及 requirements-dev.txt。组合入口同时提供原通知与待办、会话质检和客户咨询，同一端口只需启动这一个进程。

~~~powershell
Set-Location backend
wenhao_service/.venv/Scripts/python.exe -m wenhao_service --demo
~~~

- [质检工作台](http://127.0.0.1:8004/api/wenhao/web/quality_codex/) 选择演示管理员，或输入 mock_admin。切换身份可用 mock_employee（员工 4）和 mock_student（学生 5）。
- [客户咨询](http://127.0.0.1:8004/api/wenhao/web/quality_codex/chat.html) 选择新咨询，发送“我要投诉”，查看转人工回复。结束并给 2 星。回工作台刷新，查看敏感词和低分原因。同一场会话只有一个在办质检任务。
- 对具体消息标注问题，指派给 4，退出并以 mock_employee 登录，提交整改结果。管理员再次登录后复核通过。并发修改会提示刷新。
- [消息与待办](http://127.0.0.1:8004/api/wenhao/web/) 可以查看站内信和对应待办。使用同一标签页会延续员工登录。通知队列每分钟处理，遵守免打扰和频控。消息与待办的演示库与旧启动入口独立。
- 本地演示只监听回环地址，使用 tmp/suite.db，首次填充模拟数据，不触发真实模型调用和外部发送。模拟身份不可暴露到公网。手机真机通过受控 HTTPS 开发网关访问，PC 和手机使用同一路径。匿名身份依赖当前浏览器保存的随机凭证，清除站点数据后无法恢复。登录后按平台用户 ID 访问，不自动合并匿名记录。

## 服务与数据

沿用 [文浩服务配置](../README.md) 的 DB_DSN、鉴权、通知和渠道环境变量。在团队扩展表获准并已建好 chat_session、chat_message、todo_item、notification_log 的 MySQL 8 环境中，执行文浩增量 DDL 后使用组合入口初始化。正式环境关闭 MOCK_BASE_SERVICES。启动前确认旧版进程没有占用端口。

~~~powershell
wenhao_service/.venv/Scripts/python.exe -m wenhao_service --install
wenhao_service/.venv/Scripts/python.exe -m wenhao_service
~~~

安装复用 Store.install，核对已安装的 wh_ 表。会话与消息复用现有 chat_session、chat_message。新表 wh_quality_session 存渠道、访客凭证摘要、评价与任务状态，wh_quality_evidence 存消息来源、审计编号和风险证据，wh_quality_annotation 存标注及处理历史。系统通过业务 ID 关联。人工客服在原消息表的 role 为 assistant，扩展表 source 为 human。消费方应读取 API，禁止直接展示原表，尤其是被拦截的回复。

首次由全局管理员登录保存质检规则，明确可登录的质检员工 ID、保存期限、渠道、抽检比例和检查时间后开放会话。默认值仅供联调。全局管理员沿用原服务 admin、ops 和指定 manager。其余员工仅可访问当前分配给本人的会话。整改需手动填写有效员工编号，当前未接组织通讯录。任务到期提醒复用“其他事项”的规则，正式环境在提醒策略里启用并设为截止时间模式。启用前注意同类待办共享此规则。

- 每分钟检查超时。上海时间达到设定时间后，每天执行一次到期清理及抽检。暂停抽检不暂停清理。普通、标注、高风险示例分别 90、180、365 天，从会话结束计时，高风险优先。到期结束未结待办并删除本模块登记的会话、消息、证据、标注和评价。独立审计、通知、备份及外部系统保留策略需分别管理。手动抽检只在当日清理尚未执行且达到时间时连带执行例行清理。
- 风险、低分即时进入复核。默认 3 星优先全检，其余按符合条件的最高比例抽样。已处理的抽样批次不会重复抽。风险列表包含已办结会话。满意度按 4 到 5 星占有效评价的比例计算。日期筛选以最后消息时间为准。
- 规则匹配可能误报或漏报，尤其是复杂否定、隐晦表达。辅助质检仅读取当前会话并展示建议，人工确认后登记标注或整改。不会自动改动 FAQ 或知识库。

## 客服与 Dify 联调

[接口文档](http://127.0.0.1:8004/docs) 中 M2-12 分组使用 /api/wenhao 前缀。账号请求头使用 X-Session-Token，访客使用 X-Visitor-Token（客户端安全生成的 UUID，长度 32 到 128），不接受前端指定 user_id。写操作的预览接口先提交请求体查看 preview，再以相同内容和 confirm=true 提交。质检处理还需携带最新 version。

1. POST /chat-sessions 传 channel（pc、h5、wechat 或 mini）和可选 name。GET /chat-sessions 按身份分页，GET /chat-sessions/{sid} 获取客户可见消息。
2. POST /chat-sessions/{sid}/messages 仅接收用户 content 与 8 到 64 位唯一 event_id。重试复用原编号。服务端按会话去重，禁止访客冒充客服。
3. 与吕庆约定以下两种答复方式，选用一种。通过渠道对外发送时只使用筛查后的结果。
   - 主动调用时在本地 .env 配置 WENHAO_AGENT_URL、WENHAO_AGENT_KEY。适配器接收 X-Service-Key 和 session_id、message_id、脱敏 content，返回统一响应体。data 示例为 `{"source":"rag","operator_id":4,"primary_model":"qwen-plus","content":"请补充意向院校","citation":"入学指南 v2","latency":320}`。上游按 message_id 去重。失败回退到本地知识检索或固定提示。
   - 外部客服系统编排时留空 WENHAO_AGENT_URL。由可信服务携带 X-Service-Key（WENHAO_CHAT_KEY）调用 POST /chat-sessions/{sid}/replies，传上述 data 字段及 event_id，返回 blocked 和 content。组合入口默认按本地 FAQ 和公开文档答复，外部回复避免重复发送。前端没有服务密钥。转人工通过 /chat-sessions/{sid}/handoff 登记，接待后只允许接待人使用 /reception/{sid}/messages 回复。
4. 模型生成的回复必须传 primary_model，model 与 rag 来源强制校验。faq、fallback 仅用于固定话术，faq 与 rag 必须提供 citation。正式审计默认调用俊杰 /api/junjie/audit/check，可由 WENHAO_AUDIT_URL 覆盖。独立模型通过且提供审计编号才保存生成结果，审计日志由审计服务维护。
5. POST /chat-sessions/{sid}/close 和 /ratings 先预览后确认。工作台通过 /quality/sessions、/reviews、/quality/sample 和 /quality/settings 管理。
6. 导入 [质检工作流](../../../dify/wenhao/quality_codex/M2-12_quality_review.yml)，核对模型供应商和授权范围。工作流预设通义 qwen-plus，可替换为团队已启用模型。发布后在服务端 .env 设置 DIFY_BASE_URL（含 /v1）及 DIFY_WENHAO_QUALITY_API_KEY。仅在点击“辅助质检”时发送经过联系方式过滤的会话文本，其他个人信息仍可能出现在自由文本中。接入前确认模型环境获准处理该类数据。超长会话转人工查看。工作流输入 transcript，输出 advice，无写库工具。

## 回归

在 backend 目录执行。测试使用独立临时 SQLite 库与 HTTP 替身，不修改共享数据库。

~~~powershell
wenhao_service/.venv/Scripts/python.exe -m pytest -q wenhao_service/quality_codex wenhao_service/tests
~~~
