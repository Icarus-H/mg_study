# 双端新 UI 集思广益简报与设计前准备

> 2026-12-19 · 供明日设计会、impeccable、frontend-design 与 Playwright 使用。当前交付是设计稿和[离线一页对照](ui_preview/visual_directions_preview.html)。未改 frontend。接口、阻塞项与启动顺序查[合流手册](2026-12-19-merge-runbook.md)。

**会上要决定两件事**　先用同一条“选项目 → 注册 → 激活 → 主动进入学生中心”任务比较 A/B/C，再单独讨论官网 AI 咨询的承载方式。身份、分流、权限和数据边界已经确定。两套独立 Web 入口共享术语、状态色和表单反馈，企微与免密 H5 承接提醒、快办和材料，不另建原生小程序。

## §1 五位队友前端盘点

以本地分支 Git 树为准。只评估已提交资产，不推断个人电脑上的页面。下列五个目录都未见 Vue、React、Vite 或其他 Web 打包工程。

| 分支与目录 | 技术栈和实物 | 核心页面与可复用范围 |
|---|---|---|
| `feat/zenan@7f9acbb` · `frontend/zenan_web/` | 仅 .gitkeep | 无可迁页面。用 8002 抽取结果、报告、预览差异与确认契约新建研判台 |
| `feat/lvqing@e1b9eae` · `frontend/lvqing_web/` | 仅 .gitkeep | 无现成客服窗或报名页。项目活动、候补和多意图逻辑可接，聊天统一由官网入口处理 |
| `feat/wenhao@e72036b` · `frontend/wenhao_web/` | 原生 HTML/CSS/JS，无构建。index.html、app.js、style.css、assistant/desk.js、quality_codex/{index,chat}.html | 消息、待办、提醒规则、发送记录、模板、人工接待、问答资料、质检。可拆已读反馈、批量筛选和 FAQ 版本审核。`/api/wenhao/web/` 旧站不整站嵌套。wechat/mini 与 official/menu.json 仅作渠道参考 |
| `feat/junjie@db14e44` · `frontend/junjie_web/` | 仅 .gitkeep | 无日报台、图表或审计台可搬。用组织搜索和报告版本接口新做，缺审计和口述日报时不画可用入口 |
| `feat/qimei@e795a42` · `frontend/qimei_web/` | 原生 index.html、styles.css、app.js、workspace.js，无构建，服务内 `/qimei/` | tabsForUser 分学生助手、心理、学业、进度、生活、增值，另有教师预警/后台和监护人视图。复用进度时间线、考务、材料流程。排除原 Bearer 登录、监护人分支、风险明细和本地角色判定 |

整合时以 `frontend/junqin_web/` 现有表单、确认与 H5 深链行为为回归参照。官网和工作台各自打包，禁止在官网交付员工页面后再用 CSS 遮挡。统一数据适配层仅消费允许字段，队友目录保持独立。

## §2 /portal/ 状态机与页面地图

### 2.1 四个可见状态

| 当前状态 | 页面地图与主动作 | 事件 → 下一状态 |
|---|---|---|
| P0 未登录访问态（默认） | 官网首页、项目与课程、活动讲座、常见问题、AI 咨询、弱化登录/注册。手机扫码也进此态 | 无有效会话留 P0。注册成功或潜客登录 → P1。正式学生登录 → P2。教职工凭据正确也拦截 |
| P1 官网登录态 · prospect | 保留当前位置与内容。个人中心显示脱敏资料、签约说明及“激活学籍”。选择绑定码或学号+注册手机，预览后确认 | 取消或失败留 P1。激活成功替换会话、清空临时记忆 → P2。员工代办转正导致旧会话撤销时清理并重新登录 |
| P2 官网登录态 · student | 仍在官网原页面。个人区显示“进入正式学生中心”，无激活按钮。此时 AI 已自动走正式学生流程 | **只有用户手动点击**，复查 role_code=student 且 can_enter_student_center=true → P3。登录成功、聊天、激活均不自动跳 |
| P3 正式学生中心 | 今日事项、请假、反馈与投诉、成绩、学生助手、返回官网。学业节点、申请进度、生活、材料按授权逐个接入 | 返回官网 → P2，保留项目位置和学生会话。失效或本机退出 → P0，清空身份与缓存 |

- 导航示例（拟定 Hash）为 `/portal/#projects`、`#events`、`#account`、`#account/activate`、`#student/leave`。新开官网默认 P0，已有会话先 GET `/api/junqin/auth/me`，验证成功恢复对应官网态。P0/P1 猜学生深链静默回官网。预载期间只渲染公共内容，禁止闪现上次身份。
- `POST /api/junqin/auth/login` 显式 `portal_scope="portal"`，工作台用 `"workbench"`，不可依赖默认 any。用户名+密码或手机+验证码二选一。教职工进官网返回 HTTP 403/code 4003，停在登录页并给“前往员工工作台”链接，到 `/workbench/` 重新登录，不转发密码或令牌。反向误登同样拦截。401 表示凭据错误或会话失效，不误导为跨端。普通越权路由静默回落。
- 页面状态来自 `app/core/auth.py:profile` 的 role_code、can_enter_student_center、visible_modules、capabilities、demo_enabled。潜客 user_type 也是 student。`verify-context` 返回中刻意移除入口标志，不能用来代替客户端档案。当前 `api/v1/auth.py` 未见独立退出接口，需补服务端撤销；仅清浏览器不能验收令牌失效。

### 2.2 注册、签约、转正

以下均 POST，前缀 `/api/junqin`。示例为字段组合，敏感输入只在提交时使用，不写日志或浏览器历史。

| 界面 | 请求与反馈 | 边界 |
|---|---|---|
| 注册 | `/portal/register` 传 phone、real_name，可选 username，password（6–255）与 code（6 位）二选一。`/auth/sms/send` 传 phone、scene=register 或 login | 模拟短信依赖 DEMO_ENABLED 与 SMS_TEST_CODE。成功为 prospect 和 session_token，不创建正式身份。登录短信不能注册 |
| 工作台签约 | `/workbench/students/enroll` 传 user_id 或 phone，可带 student_no、school、major、grade、abroad_country、class_teacher_id。issue_binding_code_only=true 发码，false 直接关联 | 预览传 preview_only=true，核对脱敏对象，确认原字段再传 false。发码返回 binding_code、expire_time，7 天内一次有效，单独安全交付，不进地址栏。直接关联后返回目标档案，不能替换员工自身登录态 |
| 个人中心激活 | `/portal/activate-student` 携 X-Session-Token，二选一 `{"binding_code":"<一次性码>","preview_only":true}` 或 `{"student_no":"<学号>","phone":"<注册手机>","preview_only":true}` | 预览不消耗码，确认后同一方式传 false。两接口 preview_only 默认 false，首请求必须显式设 true，改字段即作废预览。后端未强制持有预览令牌，补强前禁止自动提交 |
| 激活回执 | 同一 user_id，关联有效学籍并撤销旧潜客会话，返回新 token 和 student 档案。刷新 /auth/me 后停 P2 | 预发给未注册手机时，密码注册需持码，短信注册后才可按学号核验该预发记录。不能接管他人学籍。两种方式混传 422，核验失败 400，重复激活 409 |

### 2.3 一个咨询接口，展示方式留白

**只固定行为。** 明天可比较右下角浮窗、首屏对话盒、客服机器人等候选。评估首屏干扰、键盘遮挡、咨询中浏览项目与无障碍焦点恢复。预览不锁定位置、尺寸、头像、动效或唤起方式。

统一 `POST /api/junqin/portal/chat`，`query` 1–4000，`conversation_id` 可选 ≤128。按 HTTP 和 code 双重判断，读取 data.route、memory_mode、answer、conversation_id、source。客户端不传角色和流程键。

| 身份 | 实际分流 | 浏览器责任 |
|---|---|---|
| 未登录 | 无 X-Session-Token，首次由服务签发 HttpOnly、SameSite=Lax 的 portal_visitor Cookie，仅聊天路径。M2 客服 Agent，customer_service / browser | 建议按标签页用 sessionStorage，刷新续聊，关闭即清。保留脱敏历史和客服会话 ID。若会后选 localStorage，补期限、跨标签退出清理及“清除对话” |
| prospect | 有效会话，服务以 prospect 对应用户区分，仍走 m2_customer_service，customer_service / browser | 按身份独立命名。client_history 选 `[{ "role":"user","content":"有哪些课程？" }]` 或 `[{ "query":"…","answer":"…" }]`，只发最近 10 项。服务端每段清洗、压紧、截 160 字 |
| student（P2 和 P3） | assistant.chat 以已验会话和 uid 调正式用户 Dify。student_service / server，另有 followups | 不发 client_history，不从客服复制会话 ID。只续本身份正式会话 ID，消息记忆交给服务端。官网与中心切换不断线 |
| 教职工或失效令牌 | 员工 403，失效 401 | 员工引导至工作台，失效先清会话再提示登录，不把原问题自动重发给匿名客服 |

**现状与缺口**　见 `app/{api/v1,schemas,services}/portal.py`、`app/services/assistant.py`。M2 开关、角色、密钥或远端不满足时可返回 source=local_rule；local- 开头的 ID 不发给远端。browser 表示临时历史由客户端维护，Chat 模式仍可能保留 Dify 会话。server 表示服务端鉴权及 Dify 记忆，当前仍透传客户端提供的 conversation_id，未见 Web 会话自动找回映射。若要求刷新后无 ID 恢复，须补服务端会话绑定和归属校验。前端尚未实现这套存储与清理。

**切换顺序**　注册、登录、激活、换号、退出、失效时先中止旧请求并丢弃迟到回包，再删旧身份的历史、会话 ID、草稿和预览，最后装入新档案。不要全站清空存储。HttpOnly Cookie 只能由服务端轮换。临时上下文不保存登录令牌、证件、联系方式、绑定码或内部数据。验证失败留在原表单，不清掉当前合法身份。

## §3 /workbench/ 导航与六角色隐身矩阵

导航按工作频率排列。先是今日待办、消息和企业助手，再按授权插入客户研判与跟进、学生综管（请假、工单、成绩、签约）、组织与日报、报告、客服运营、集成与对账。默认打开首个可用页面，手机把主任务前置，列表转详情单列，审批前固定核对区。

### 3.1 已下发的权限

依据 `app/core/auth.py:VISIBLE_MODULES / CAPABILITIES` 和 `app/repositories/business.py:scope`。**— 表示菜单、按钮、快捷键、深链预取、搜索结果一律不入 DOM 或执行路径**，不能用 display:none 或 disabled 代替。下表原样列模块码，模块只是候选范围。无动作能力、无行权或未接通时继续隐藏。

| 模块或动作 | prospect | student | employee | team_leader | manager | admin |
|---|---|---|---|---|---|---|
| visible_modules | portal, chat, M2 | leave, feedback, scores, chat, M4 | manage, chat, M3 | manage, chat, M3, M5 | manage, chat, M1, M3, M5 | manage, integration, chat, M1–M5 |
| 官网个人中心 / 激活 | 查看、激活 | 查看、手动进中心 | — | — | — | — |
| 工作台 / 助手 | — | — | 企业 | 企业 | 企业 | 企业 |
| 官网助手 | 客服 | 学生 | — | — | — | — |
| 请假查看 | — | 本人 | — | 所带或指派 | 部门 | 全部 |
| 请假申请 | — | 新建 | — | — | — | — |
| 撤销、销假 | — | 本人 | — | — | — | 可操作 |
| 审批预览、批准、驳回 | — | — | — | 行内 | — | 行内 |
| 工单查看 | — | 本人 | 指派 | 所带或指派 | 部门 | 全部 |
| 新建投诉 | — | 新建 | — | — | — | — |
| 补充、评价 | — | 本人 | — | — | — | 可操作 |
| 普通跟进 | — | — | 指派 | 行内 | — | 行内 |
| 升级跟进专用动作 | — | — | — | — | 部门升级件 | 可操作 |
| 成绩查看 | — | 本人 | — | 所带 | 部门 | 全部 |
| 成绩录入、改分 | — | — | — | 所带 | — | 行内 |
| 集成配置、故障注入、对账 | — | — | — | — | — | integration.manage |

动作键逐项绑定。`assistant.chat` 六角色都有，官网激活用 `portal.view / portal.activate_student`。请假为 `leave.view/create/cancel/return/approve`，工单为 `feedback.view/create/supplement/rate/follow/escalated_follow`，成绩为 `score.view/create/edit`。斜线后的动作沿用同一前缀。销假另受枚举迁移门禁。演示换号仅 demo_enabled 的隔离演示环境，正式官网不渲染。

### 3.2 跨组候选面板（提案，默认全部关闭）

目前没有逐项下发下列跨组动作。表中列出**补齐动作授权后的最大范围**。每项必须取统一模块、业务服务返回的操作权限、数据范围和功能就绪状态的交集。未签收一律按 — 处理，前端不可据角色硬开。

| 功能 | prospect | student | employee | team_leader | manager | admin |
|---|---|---|---|---|---|---|
| 个人消息、待办、组织查询 | — | — | 本人/查询 | 本人/查询 | 本人/查询 | 本人/查询 |
| 签约、发码 | — | — | 已授权经办 | 已授权经办 | 已授权经办 | 已授权经办 |
| M1 研判、CRM 回写 | — | — | — | — | 授权范围 | 授权范围 |
| M4 节点、进度、生活 | — | 本人 | — | — | — | 授权管理 |
| M5 报告 | — | — | — | 指定部门当前正式版只读 | 范围内非心理 | 授权汇总 |
| M5 生成、调度、导出 | — | — | — | — | 逐项授权 | 逐项授权 |
| M2 知识、接待、质检配置 | — | — | — | — | — | 业务管理授权 |
| 服务发通知、执行调度、原始审计请求 | — | — | — | — | — | — |

`enroll` 当前只校验 STAFF_ROLES，尚缺单独签约 capability 和经办范围。文浩 `GET /me` 另有 admin、suite、mock，白名单经理不自动获得 M2。口述日报、M0-04 管理页及未接通的 M4 均不露占位。行权失效时卸载旧内容并清查询缓存。

工单再按记录状态裁剪。经理须同时满足部门范围和 `escalated_level >= 2`。跟进按 pending → processing → resolved → closed 逐步推进，解决前须填 solution。仅 pending / processing 提供补充，仅 resolved / closed 且尚未评价时提供评分。请假仅 pending 可撤销、approved 可销假，均带最新 version。

**六列共用的字段禁区**　心理高危原因、风险等级、触发词、原始谈话、跟进记录、risk；研判原始权重与分值、dimension_scores、composite_score、负向标签；手机号/邮箱原文、contact_info 原值，全部禁止前端透出，管理员也不例外。只允许安全结论、匿名汇总、必要的掩码联系方式。用户主动输入仅在当前表单处理。服务端按字段白名单序列化，连同网络响应、下载、导出、图表提示、无障碍名称、错误、日志和存储一起检查。禁止把 SQL 模板、模型思考过程、服务凭证、原始快照、企微标识或未净化 HTML 送进 UI。

## §4 六人后端 → 双端面板数据契约

表内路径前补 `/api/<成员>`。请求体默认 JSON，登录后用 X-Session-Token。先验 HTTP 成功再验 code=0，以下为 data 中需要的字段。表中列出的是服务源码可见接口，不代表已完成跨服务鉴权。公开前按 §3 过滤，服务专用调用永不从浏览器直发。

| 成员 / 面板 | 方法、相对路径与输入 | 消费字段 / 接入门禁 |
|---|---|---|
| junqin · 官网身份、签约、聊天 | §2 的注册、登录、激活、签约、聊天。工作台 POST `/dify/chat` 传 query、conversation_id | 登录/注册/激活确认读 session_token 及平铺档案。员工助手只读 answer、source、conversation_id、可选 followups |
| junqin · 学生/综管请假 | GET/POST `/leave/requests`，创建传 leave_type、start_time、end_time、reason，可带 attachment_url、idempotency_key。审批 POST `/{id}/preview` 再 `/{id}/approve`（接在 requests 后），传 version、status、approval_comment | 列表为数组，取 id、status、version、起止时间。预览 before、after、preview_token、expires_in=300，确认附 token。撤销和销假分别 POST `/{id}/cancel`、`/{id}/return`，带 version，撤销可带 cancel_reason |
| junqin · 投诉 | POST `/feedback/preview` → POST `/feedback/tickets`，ticket_type、content、可选 title、attachment_urls。GET 同列表，PATCH `/feedback/tickets/{id}` 传 version、status、solution | summary、category、summary_source，存单后用 id、status、version。提交会重新摘要，预览与最终需复核。补充/评价 POST 详情后缀 /supplement 或 /rate |
| junqin · 成绩 | GET/POST `/scores`，录入 student_id、course_name、semester、score、remark。POST `/scores/{id}/preview` 后 PUT `/scores/{id}`，传 version、score、remark，确认附 preview_token | id、course_name、semester、score、version。409 刷新重审，禁止复用旧预览 |
| junqin · 管理员集成 | GET `/integration/health`、`/integration/logs`，PATCH `/integration/connectors/{code}` 传 sim_behavior=normal/timeout/error，POST `/integration/sync` 传 connector_code、idempotency_key，POST `/integration/reconcile` | connectors、status、retry_count、reconcile_status。仅隔离环境演示故障→三次退避→恢复→补偿 |
| zenan · 来源与研判 | POST `/sources/text` 传 content、auto_extract、可选 subject_type/subject_id。POST `/reports/generate` 传 subject_type=potential/formal、subject_id、可选 product_line/polish | id、parse_status、parse_error，report_id、product_line、llm_mode。只映射 report 的安全结论。原始 extraction、证据和评分留服务侧 |
| zenan · CRM 写回 | POST `/write-ops/preview`，action_id=crm.lead.upsert_from_report、params、conversation_id、turn_id，可信服务提供 operator_id/operator_role。新轮 POST `/write-ops/confirm`，带 request_id、confirm_token、confirm_turn_id、原会话与操作者 | changes、warnings 先脱敏。确认读 status、audit_status、audit_log_id。待统一审计后启用。不得让 LLM 确认或承诺底价 |
| lvqing · 官网活动 | GET `/events?include_ended=false`，POST `/events/{event_id}/register` 传 customer_name、contact_info，可带 remark，身份由服务绑定 | events[].id/event_name/start_time/location/max_participants/current_participants、total。registered 或 waitlisted，后者读 waitlist_position。缺原生预览，先补确认与防重 |
| lvqing · 客服能力参考 | POST `/chat/message` 传 message、session_id、channel | reply、primary_intent、pending_intents、citations、recommendations、handoff。与官网 query/answer 结构不同，禁止前端绕过 portal/chat |
| wenhao · 今日工作 | GET `/me`、`/todos/summary`、`/todos?closed=false&offset=0`、`/messages?offset=0`，POST `/messages/{id}/read` | uid、admin、suite、mock，open/overdue/unread，任务 id/title/due_time/priority/status/target_url，消息 read_time。深链按白名单解析，服务头写待办见手册 |
| wenhao · 问答运营 | GET `/knowledge`，POST `/knowledge/preview` 传 question | faq[].id/question/answer/status/version/hits，source、answer、citation、score。此处检索分与客户评分分离，质检原文不外发 |
| junjie · 组织 | GET `/org/search?q=…` | departments、employees、department_total、employee_total。仅映射岗位、姓名和脱敏信息。原接口缺身份门禁 |
| junjie · 报告 | GET `/report/reports?is_formal=1&is_current=1`，POST `/report/preview` 传 report_type=daily_summary、report_date、可选 template_config，再 POST `/report/reports/{report_id}/confirm` | id、version_no、stage、is_formal、is_current、安全报告内容。预览已写草稿。现阶段以全公司日报汇总为准。由可信服务处理 X-User-Id，M5 输入与 SQL 仅后端使用 |
| qimei · 学生学业与进度 | GET `/academic/deadlines` 可选 include_done、country、exam_name，GET `/progress` 可选 student_id | items[].title/deadline/days_left/is_overdue/status、total，进度 stage_label/is_stuck、summary.stage_counts。学生仅本人，待补模块和迁移 |
| qimei · 学生助手子流程 | POST `/chat/messages` 传 content、可选 session_id/language | reply、intent_label、suggestions。剔除 risk。只由正式流程接入，禁把 portal 绑定码当 Dify 绑定凭据 |

## §5 三套差异化视觉方向

[打开单文件预览](ui_preview/visual_directions_preview.html) · 仓库位置 `docs/junqin/ui_preview/visual_directions_preview.html`。可离线切换 A/B/C，左右或上下对照官网与工作台。均为静态样张，示例不代表已发布项目或真实待办。中文字体先用本机回退，定稿后确认离线字体授权。

| 方向 | 风格隐喻与官网 | 工作台 | 色彩与字体倾向 | 收益、代价与答辩适配 |
|---|---|---|---|---|
| A · 学院年鉴 | 招生简章的扉页。纸色留白、校舍线描、宋体项目标题，学生中心沿用目录层级 | 深绿页眉、细线台账，日期与状态同列对齐，适合档案复核 | 象牙 #F7F4EA、墨绿 #123F36、砖红 #A23D2C。思源宋体搭黑体 | 稳重，适合校方与家长，投影时要加粗细线。适合强调机构可信度与材料核对 |
| B · 航线图 | 广州出发的目的地导览，路线和站点串起项目、学籍和学生进度 | 蓝色任务栏、按时间排序的队列、右侧当前任务摘要，下一步明确 | 雾蓝 #EAF3FF、钴蓝 #1749B5、深海蓝 #10264A。现代黑体和等宽数字 | **优先试讲**。最容易讲清身份跃迁和多端接力。路线要配文字，移动端折为纵向，避免装饰挤占任务 |
| C · 校园公告栏 | 讲座海报与日程，醒目日期、错位大字和暖色纸张，适合活动驱动 | 近黑文字与浅灰底，今日/稍后分组，重点件高亮，降低官网的颜色强度 | 杏黄 #FFDC70、炭黑 #242321、绛红 #932F42。粗黑标题与紧凑正文 | 远距离辨识强，招生演示有记忆点。密集报表需克制用色，慎用大面积强调，适合短时答辩 |

**给设计与实现工具的共同输入**　官网以访客理解项目、轻松咨询为主，学生中心以自助办理为主，工作台以准确处理队列为主。用同一条请假和同一条工单对比三稿，分别检验投影可读性、手机单手操作、查到待办的时间与确认前信息完整度。保留加载、空、失败、降级、过期、冲突和成功反馈。颜色同时配文字，常规正文对比度至少 4.5:1，键盘焦点可见，触控目标建议 ≥44 px，尊重减少动态效果设置。

## §6 明日 UI 完工后的 Playwright 验收清单

以下均待实施后执行。使用隔离库，桌面 **1440×900** 与移动 **390×844** 各跑一遍 P0 和六角色。角色独立 BrowserContext，另开同一上下文专测换号。操作前监听 console、pageerror、requestfailed、response；每次换页重新抓取可访问树。仅保存脱敏截图、状态与断言，关闭含登录体或 Cookie 的原始追踪。

| 勾选 | 操作 | 必须观察到 |
|---|---|---|
| □ | 新上下文访问 /、扫码对应 /portal/，切项目、活动、返回 | 默认 P0，无自动演示登录、无后台包请求。两宽度无页面横滚、遮挡和焦点丢失 |
| □ | 访客问课程，刷新追问，再用另一上下文打开 | POST 仅走 portal/chat。首轮无会话头，有隔离 Cookie。刷新保留本标签临时历史，另一浏览器空白。检查存储和最多 10 项回传，无敏感值 |
| □ | 注册后换潜客，问学费和讲座报名，继续副意图 | 只见个人中心与两条转正入口。旧游客历史不串入，customer_service/browser，副意图有提示且可继续，不承诺底价 |
| □ | 两个测试账号分别走发码、学号+手机。预览取消、改值、混传、过期、冒领、重复激活 | 取消不转正，错误不改角色。成功同一 user_id，旧令牌失效，清临时历史、ID、草稿、迟到响应，停 P2 |
| □ | 直接学生登录或员工代办转正后重登，未点中心先聊天，再手动进入并返回 | 原官网位置保留，两处均 student_service/server，续正式 ID，无 client_history，无 M2 旧 ID。问请假和成绩再“继续”，同一会话无串线 |
| □ | 四类员工在官网登录，反向用 prospect/student 登录工作台。测试失效 token、猜深链、刷新、后退 | 跨端 403 并正确引导，不持有错误身份。普通越权静默回落，无敏感页面闪现 |
| □ | 按 §3 对每个隐藏菜单、按钮、快捷入口做 DOM 计数，切换用户、移动抽屉、键盘导航后复测 | 禁项 count()=0，包含隐藏节点的选择器也为 0。无无权预取，伪造 user_id、X-User-Id、跨班记录均不能越权 |
| □ | 注入合成手机号、邮箱、研判及风险哨兵值，检查响应、DOM 属性、提示、缓存、日志与导出 | 联系方式只见掩码，原始评分、负向标签、心理详情、思考文本、密钥均无命中。用户输入表单不回显历史原文 |
| □ | 学生提交请假，老师预览取消再确认，重复点、旧 version、过期令牌、审计失败，跟踪待办和通知 | 只有有效确认和独立审计放行后改态一次。经理无审批，员工仅指派工单。真通知看 deliveries，办结后待办关闭 |
| □ | 管理员隔离通道注入故障、三次退避、恢复对账；模拟 M2 不可用后恢复 | 普通用户无管理节点，降级可识别，真实远端验收须 source=dify，写请求不自动重演 |
| □ | 两视口逐页检查控制台、网络、缩放、软键盘、弹窗底部、键盘 Tab/Esc | 正常路径 console.error 与 pageerror 均为 0，无资源 404。负例单列预期 HTTP 错误，不忽略脚本异常。按钮可达、焦点回到触发点 |

建议在实现时给受控动作保留稳定的 data-action，例如 `leave.approve`。以下为 Playwright 已有 page 上的断言示意，选择器须与明日页面同步，不能用仅检查“不可见”的断言替代。

```js
const forbidden = page.locator('[data-action="leave.approve"]')
if (await forbidden.count() !== 0) throw Error('非审批角色渲染了审批动作')
const overflow = await page.evaluate(() =>
  document.documentElement.scrollWidth > document.documentElement.clientWidth)
if (overflow) throw Error('页面出现横向溢出')
```

验收记录每行填“视口、身份、步骤、实际路由、HTTP/code、预期与实际、脱敏证据、Owner”。分开记录离线样张、Mock 演示和真实联调。
