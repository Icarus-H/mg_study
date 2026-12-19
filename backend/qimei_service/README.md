# 齐镁服务（qimei_service）

学生成长服务后台 + 学生/老师网页端 + Dify 工作流定义，覆盖六个模块：
**心理关怀 / 学业考务 / 进度追踪 / 生活支持 / 增值转化（含老带新）/ 高危预警（心理高危 + 业务高危）**。

> 本目录是齐镁独立模块的完整交付，不修改其他成员的模块目录与公共文件（仅按 `docs/TEAM_DEV_GUIDE.md` 约定使用统一数据、鉴权与跨组服务接口）。

## 1. 目录结构

```
backend/qimei_service/
├─ main.py                 FastAPI 入口：注册 /api/qimei 路由 + 托管前端静态页 /qimei/ + 定时任务生命周期
├─ config.py               环境变量配置（.env）
├─ db.py / models.py       SQLAlchemy 引擎与会话、ORM 模型（含 56 张齐镁扩展表）
├─ migrations.py           启动自动迁移（仅齐镁自有表：补列 + 建 56 张扩展表 + 种子数据）
├─ deps.py                 鉴权（JWT / 开发登录 / 网关头）、角色、数据范围、监护人授权判断
├─ clients.py              跨组服务客户端：俊杰审计 / 吕清 LLM / 文浩通知 / 泽南 CRM（默认 Mock 降级）
├─ routers/                按模块拆分的 API 路由（含 admin 后台、guardian 监护人只读）
├─ services/               业务逻辑（规则 + 情绪知识库 + 多轮槽位 + 定时推送 + 人工转接）
├─ scripts/test_fee_access.py  学生账单与质量指标的数据隔离回归（内存 SQLite，不依赖运行中的服务）
├─ scripts/smoke_test.py   端到端冒烟测试（61 项，覆盖权限/越权/六大模块/老带新）
├─ scripts/smoke_test_five_pains.py  五大痛点扩展冒烟测试（58 项，覆盖 workspace/doc-ai/lifecycle/fees/guardian/资产）
├─ dify/qimei_assistant.yml  Dify Chatflow 工作流 DSL（0.1.5，advanced-chat，输入后先检索 Dify 公开知识库，转发后端对话接口并经第二模型二次审核）
└─ .env.example            本地演示配置示例
frontend/qimei_web/
├─ index.html              登录 + 单页应用入口（学生/教师/顾问/经理/管理员 + 后台管理中心页签）
├─ styles.css              页面样式
├─ app.js                  页面逻辑（纯原生 JS，无构建依赖）
└─ workspace.js            透明申请管理中心/学生数字档案/文书协同/全周期/费用与质量指标页面逻辑
```

### A1 学生账单权限回归

在仓库根目录运行 `python -B backend/qimei_service/scripts/test_fee_access.py`。测试仅使用合成数据，预期 5 项通过。改动费用路由、服务或学生身份解析后重跑，另在隔离服务上检查登录失效和页面重试。

学生查询 `GET /api/qimei/fees/overview` 不需要传 `student_id`。总览、合同、明细和评价读取都拒绝学生指定非本人编号。没有合同和明细时显示“暂无账单”，零元明细仍显示总览。请求失败可以重新加载，失效会话需重新登录。质量指标只允许已有授权的工作人员查询，指定编号需要先通过数据范围校验。内部 `fees_overview(db, student_id)` 仅供已完成鉴权和范围校验的调用方使用。

### A2 学生档案与任务可见范围

学生进入「申请中心」查看任务、本人记录的沟通和档案摘要。任务列表、申请统计、申请详情、档案与摘要都只展示本人可见任务。已完成任务仍计入申请任务总数，不再列入档案待办。内部备注、沟通纪要、心理风险等级和情绪标签不进入学生摘要。监护人须先取得对应范围的授权，授权不会使内部任务或内部纪要公开。

沟通只展示来源为学生且作者与当前学生账号相符的原始记录。确认纪要不代表发布。由纪要提取的任务默认不公开，历史描述以“来源：沟通记录 #”开头的任务也按内部草稿处理。如确需公开，应核对标题，移除描述中的内部来源信息，再明确标为可见。此次不迁移历史记录，也不撤回已发通知。

在仓库根目录执行 `python -B backend/qimei_service/scripts/test_workspace_visibility.py`。测试使用内存数据库、虚构记录和模拟模型，覆盖筛选、分页、计数、档案、摘要输入与回退、任务通知和员工读取兼容性。修改工作区服务后重跑，页面改动后另测学生任务切换、沟通和摘要。

### A3 监护授权和文书会签（仅后端）

学生通过 `GET /api/qimei/workspace/guardians` 查询本人已登记的监护关系，使用服务返回的授权记录 id 调用 `POST /api/qimei/workspace/guardians/{id}/scope`。登记关系仍走原有管理流程。新增关系和未配置范围的历史关系默认没有数据权限，需学生明确授权。前端本次未改动。

| 请求体 | 效果 |
|---|---|
| `{"visible_scopes":["progress"]}` | 仅查看进度，不参加文书会签 |
| `{"visible_scopes":["documents"],"can_confirm_documents":false}` | 仅查看文书 |
| `{"visible_scopes":["documents"],"can_confirm_documents":true}` | 查看文书并参加会签 |
| `{"can_confirm_documents":false}` | 仅停用会签，保留查看范围 |
| `{"visible_scopes":[]}` | 清空查看及会签权限，关系保留，可重新设置 |
| `{"status":"revoked"}` | 撤销关系，该记录不可重新启用 |

`state` 区分 unconfigured、cleared、active、revoked、expired、superseded。以最新关联记录为准。只读权限不推导出会签权限。已有会签许可在范围编辑时仅当保留 documents 才延续。查看范围支持 progress、documents、tasks、materials、applications、communications、offers、predeparture、fees。字段格式错误或会签缺少文书查看权时返回 400，不改变原授权。

仅当前版本参加会签。多人会签沿用任一有效会签人处理即完成的规则。最后一位会签人失效时，当前待会签文书退回学生复核，确认历史保留，不自动签署。变更权限或撤销时同步重算，时间到期后立即停止访问，启用调度后在下一轮 guardian_pending 任务重算。过去已发送的消息无法撤回。

在仓库根目录运行 `python -B -X utf8 backend/qimei_service/scripts/test_guardian_access.py`，仅使用内存数据库及模拟通知和审计。无需新增依赖或数据库迁移。

## 2. 快速启动

前置：Python 3.10+、MySQL 8（本机 3306），数据库 `education_service` 已用 `docs/db_init.sql`、`docs/db_seed.sql` 初始化；本服务启动时会自动建库/补齐扩展表/补列/种子数据。

```powershell
cd D:\mg_study\backend\qimei_service
# 1) 准备配置（仓库中已有本地演示 .env，可直接修改；敏感值不要提交）
# 2) 启动（默认 8006 端口；也支持 QIMEI_PORT 环境变量）
python -m uvicorn main:app --host 127.0.0.1 --port 8006
```

访问：
- 网页端：`http://127.0.0.1:8006/qimei/`（若前端单独部署，可加 `?api=http://127.0.0.1:8006` 指定后端地址）
- 接口文档：`http://127.0.0.1:8006/docs`（接口前缀 `/api/qimei`）
- 冒烟测试：`python scripts\smoke_test.py`（需服务已启动）

演示账号（`QIMEI_DEV_LOGIN=true` 时在登录页一键登录，无需密码；也可 `POST /api/qimei/auth/dev-login {"username": "..."}` 获取 token，字段为 `data.token`）：

| 用户名 | 角色 | 说明 |
|---|---|---|
| `stu_zhangmingyu` | 学生 | 张明宇，留学申请中（班主任=林老师） |
| `stu_lixinyi` | 学生 | 李欣怡，国内考研 |
| `stu_wanghaoyu` | 学生 | 王浩宇，留学申请中 |
| `teacher_lin` | 教师/班主任 | 林老师，可看本班学生 |
| `sales_chen` | 顾问 | 陈顾问，增值线索/老带新/生活政策只读 |
| `manager_zhang` | 部门经理 | 张经理，可看全部学生 |
| `admin` | 管理员 | 全部权限 |

## 3. 角色与鉴权

- `Authorization: Bearer <token>`；**学生端仅可访问本人数据**，工作人员按班主任归属/顾问负责/经理/管理员范围访问；学生之间完全隔离。
- **监护人**：系统角色 `guardian`，默认无权访问任何学生数据；只有管理端为学生创建了 `active` 且未过期的 `student_guardian_authorization` 授权后，才能通过 `/guardian/children`、`/guardian/children/{id}/overview` 只读查看被监护人数据。
- 角色能力：
  - **学生**：学生智能助手对话（`/chat/messages`）、心理关怀（本人）、学业考务（本人节点/成绩/教务记录只读 + 考试申请 + 自定义提醒）、进度追踪（本人申请）、生活支持（只读查询 + 兴趣/政策/优惠联动）、增值转化（同意/退订、推荐项目、提交线索、发起老带新）。
  - **班主任/教师/经理/管理员**：心理预警跟进与误报、情绪记录与情绪知识库/日常问候内容/政策/视频维护、人工转接处理、业务高危预警登记与跟进、考务节点管理（创建/状态/立即扫描提醒）、考试申请管理、监护人授权、申请进度管理、生活知识增删改、增值线索推送与老带新状态登记。
  - **顾问**：增值线索/老带新/生活政策只读、被通知的升学兴趣线索、人工转接兜底处理。
- 开发登录及本地 Bearer 只用于隔离演示。关闭 `QIMEI_DEV_LOGIN` 后旧演示令牌也不再有效。正式接入启用 `QIMEI_SHARED_AUTH_ENABLED`，使用 `X-Session-Token` 经统一认证客户端验证，要求本地账号有效且学生档案匹配。客户端依赖包括 httpx 和 python-dotenv。认证不可用时拒绝请求，不回退到模拟身份。
- 同一请求只允许一个认证来源。单独的 `X-User-Id` 不提供登录权限，旧开关 `QIMEI_TRUST_GATEWAY_HEADERS` 不再使用。如网关附带用户编号，必须与验证结果一致。

## 4. 环境变量（`.env.example`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `MYSQL_HOST/PORT/USER/PASSWORD/DATABASE` 或 `QIMEI_DB_URL` | 本机 education_service | 统一库连接；`QIMEI_DB_URL` 优先级更高 |
| `QIMEI_PORT` | `8006` | 服务端口 |
| `MOCK_BASE_SERVICES` | `true` | 跨组服务（审计/LLM/通知/CRM）走本地 Mock 降级，不写别人库表 |
| `LVQING_BASE_URL` / `WENHAO_BASE_URL` / `JUNJIE_BASE_URL` / `ZENAN_BASE_URL` | 见示例 | 真实联调地址（`MOCK_BASE_SERVICES=false` 且配置后生效） |
| `ZENAN_LEAD_PUSH_PATH` | `/api/zenan/crm/lead` | 泽南 CRM 线索推送路径（**接口待泽南提供**） |
| `QIMEI_DEV_LOGIN` | `true` | 是否开启演示账号免密登录 |
| `JWT_SECRET` / `JWT_EXPIRE_MINUTES` | 演示值 / 1440 | JWT 签发 |
| `QIMEI_AUTO_MIGRATE` | `true` | 启动自动迁移 |
| `QIMEI_REMINDER_SCAN_ON_STARTUP` | `false` | 启动是否扫描考务提醒 |
| `QIMEI_UPSELL_COOLDOWN_DAYS` | `3` | 增值推荐询问冷却天数 |
| `REFERRAL_REFERRER_PERCENT` / `REFERRAL_REFEREE_PERCENT` | `5` / `5` | 历史配置，邀请接口不发放奖励 |
| `QIMEI_SCHEDULER_ENABLED` | `true` | 是否启动后台定时任务（工作日问候/课前提醒/沉默召回/考务与自定义提醒扫描） |
| `QIMEI_SCHEDULER_INTERVAL` | `60` | 定时任务扫描间隔（秒） |
| `QIMEI_MORNING_GREETING_TIME` | `07:00` | 工作日早间问候时间（HH:MM） |
| `QIMEI_CLASS_REMINDER_TIME` | `07:50` | 上课前打卡提醒时间（HH:MM） |
| `QIMEI_CLASS_START_TIME` | `08:00` | 上课开始时间（HH:MM） |
| `QIMEI_WORKDAYS` | `1,2,3,4,5` | 生效星期（ISO：1=周一 … 7=周日） |
| `QIMEI_SILENCE_RECALL_DAYS` | `7` | 满多少天未互动触发首轮召回 |
| `QIMEI_TRANSLATION_ENABLED` | `false` | 仅允许翻译白名单标签 |
| `QIMEI_PUBLIC_MODEL_ENABLED` / `QIMEI_WEATHER_ENABLED` | `false` | 分开启用公开问答与天气，模拟环境禁止外发 |
| `QIMEI_FORUM_MODERATION_READY` | `false` | 审核流程就绪后才可允许公开发帖与回复 |
| `QIMEI_TRANSLATION_TIMEOUT` | `6` | 单次在线翻译超时（秒） |

## 5. 六个模块功能与 API（前缀 `/api/qimei`）

### 5.1 心理关怀（`psych`）
- **对话入口** `POST /chat/messages` 或 `POST /psych/chat`。普通工具问答不新增心理记录，情绪支持与业务诉求分别处理。
- **危机支持** 使用经核验且在有效期内的当地求助资源，所在地不明先确认。转接派发、通知回执、人工接手与关闭分开记录。
- **业务风险** 区分流程咨询、否认、转述与本人明确诉求。退费诉求不单独提高心理风险，也不承诺处理结果。
- **关怀偏好** `GET/PUT /psych/care-preferences` 管理频率、当日暂停、免打扰和成绩引用。默认不引用成绩。
- **7 天沉默召回**：调度器按在读学生最近一次对话时间（无对话时用建档时间）计算。满 7 天首发，此后每满 24 小时且未回复推进一次，第二次问候后通知主顾问主动联系。失联跟进为业务高风险，不改心理评级。学生回复终止本轮。确认联系成功也关闭本轮。
- **跟进**：当前接收人用 GET /admin/silence-recalls 取本人待办，用 POST /admin/silence-recalls/{event_id}/feedback 提交 {"outcome":"contacted"} 或顾问提交 {"outcome":"unreachable"} 升级。优先主顾问、在职顾问、申请经办人。无顾问直接转负责人，优先同部门在职经理，再按管理角色选取；无人可接时保留待分配。调度任务复用 student_operation_log 和 student_notify_outbox。明确失败至少间隔 24 小时再提交，结果未知暂停，人工核对通知中心记录。演示和真实环境请隔离数据。
- **常见问题**：学生 GET /chat/popular-questions 查询近 30×24 小时全体学生消息，按公开问法白名单的意图和关键词归类。每条只算一次，同频按白名单顺序。最多返回 3 个固定问法，数据不足不补造，未展示原话或计数。
- **C1 回执**：真实模式要求整数业务码 0 和对象 data。审计只认 approved 加有效 audit_log_id，拒绝返回 403，不可用返回 503。紧急求助失败时仅返回求助途径，dispatch_status=blocked。通知 sent 要求正整数 log_id 和非负整数 retry_count；failed 为明确失败，unknown 需核实。中心日志号与本地 outbox_id 分开，出站记录随调用方事务提交。CRM 暂按 success=true 且 lead_id 为正整数认定，明确失败为 push_failed，未确认或冲突为 push_unknown。重复提交已推送或待核实线索不会再发。待真实契约联调，Mock 模式仅演示。
- **离线回归**：服务目录执行 python -B -X utf8 -m unittest discover -s scripts -p "test_*.py"。不需操作共享数据库或外部服务。
- **工作日定时**：工作日 `07:00` 主动发送早间正能量问候；`07:50` 发送上课打卡提醒（默认 08:00 上课），每生每日去重。
- **后台情绪记录**：`GET /admin/psych-records`（按时间、学生、情绪标签、程度筛选）、`GET /admin/psych-records/statistics`（分布统计）。
- **情绪知识库维护**：`GET/POST /admin/emotion-kb`、`PUT/DELETE /admin/emotion-kb/{id}`；日常问候内容 `GET/POST /admin/wellbeing-content`、`PUT/DELETE /admin/wellbeing-content/{id}`。
- **学生自助** `GET /psych/me/overview` 提供支持信息，隐藏内部评分、触发词及内部处理详情。
- **教师端**：`GET /psych/students`、`GET /psych/students/{student_id}/overview`、`GET /psych/alerts`、`POST /psych/alerts/{id}/follow`、`POST /psych/alerts/{id}/false-positive`、`GET /psych/statistics`。
- **人工转接管理**：`GET /admin/handovers`（按 `status`/`target_role` 筛选）、`POST /admin/handovers/{id}/close`（填写处理说明关闭）；转接记录含学生、来源（危机/业务高危/考试申请/升学兴趣）、目标角色、目标人、状态、处理说明。

### 5.2 学业考务（`academic`）
- **多轮确认**：在助手对话里说"想查德国考试/申请德国 TestDaF"等，信息不全时逐一追问国家、考试名称，确认后从数据库精确查询/申请；查不到也能重新确认，不编造。
- **节点查询**：`GET /academic/deadlines`（支持 `country`、`exam_name`、`status`、`include_done` 筛选，含倒计时）、`GET /academic/deadlines/{id}`、`GET /academic/summary`、`PUT /academic/deadlines/{id}/status`、`PUT /academic/deadlines/{id}/settings`（提醒开关与提前天数）。
- **进度变化推送**：教师新建/修改节点（变更时自动重置提醒日志）立即通过文浩通知服务/站内消息推送给学生；进度追踪模块更新也立即推送。
- **自动提醒**：新报名节点自动配置"考前 3 天、考前 1 天"两次提醒（`DEFAULT_REMIND_DAYS=[3,1]`，可被学生设置覆盖）；`POST /academic/reminders/scan`（教师/系统手动触发）、`POST /academic/reminders/scan-all`（管理员/定时任务全量扫描），同步扫描自定义提醒。
- **考试申请**：`GET /academic/exam-applications`、`POST /academic/exam-applications`（国家+考试名必填）、`PUT /academic/exam-applications/{id}/status`（`submitted`/`confirmed`/`in_progress`/`completed`/`cancelled`）；创建时自动生成 3 天/1 天考试提醒，并通知顾问/负责人，转接记录 `exam_apply`。
- **自定义提醒**：`GET/POST /academic/custom-reminders`、`POST /academic/custom-reminders/{id}/cancel`；支持"明天早上 8 点提醒我交论文"等自然语言解析（`title`、`remind_at`、`repeat_daily`）。
- **成绩/教务只读**：`GET /academic/scores`（只读 `student_score`，平均分/不及格数/学业建议，<60 标签）、`GET /academic/service-records`（只读 `student_admin_service`）。
- **教师管理**：`POST/PUT /academic/deadlines`（含 `country`/`exam_name`），支持按学生筛选查询成绩与教务记录。

### 5.3 进度追踪（`progress`）
- `GET /progress`（学生本人 / 工作人员按 `student_id` 筛选，含 `summary` 统计与卡点计数）；
- `POST /progress`、`PUT /progress/{id}`（教师/经理/班主任在权限范围内更新阶段、进度说明、下一步与预计完成时间；`handler_id` 默认当前登录人；长时间未更新/下一步为空/文本含"等待/未收到/问题"等自动识别卡点并给出提示）；
- 阶段变化时通过站内消息/通知服务推送给学生（`progress_update`）。

### 5.4 生活支持（`life`）
- **知识库问答**：`GET /life/countries`、`GET /life/knowledge`（按国家/分类/关键词筛选）、`GET /life/knowledge/{id}`、`GET /life/emergency`（按国家的紧急求助电话与应急知识 + 声明）；覆盖医疗/交通/紧急求助/日常生活等。
- **政策浏览** 单纯查询政策或视频不会自动创建顾问线索。发起联系与同意后续推荐分别处理。
- **兴趣选择** `POST /life/interests/{id}/decision` 处理历史兴趣记录。拒绝后停止跟进。
- **兴趣列表**：`GET /life/interests`（学生本人 / 工作人员筛选）。
- **政策/视频维护**：`GET /life/policies`、`GET /life/videos`；后台 `GET/POST/PUT/DELETE /admin/policies`、`/admin/videos`。
- **教师维护知识**：`POST /life/knowledge`、`PUT /life/knowledge/{id}`、`DELETE /life/knowledge/{id}`；顾问只读。
- **同学社区** `GET/POST /life/forum/posts` 新帖仅开放，删除返回 deleted。拒绝新建私密帖和修改可见性。历史私密帖仅本人可看、可删除，不自动公开。发帖仍须通过审核。公开内容使用昵称，隐藏账号和 IP 属地。`POST /life/community-actions` 提交举报、屏蔽或纠错。
- **私聊设置** 以下路径均以 `/api/qimei/life/forum/private` 开头。GET 和 PATCH `/settings` 读取及局部更新 enabled（默认 true）、anti_harassment（默认 false）、show_online（默认 true）。关闭私聊时双方不能发送，保留历史。防骚扰开启后，陌生人只能发一条，等对方回复才能继续。已读或解除拉黑不重置该限制。
- **私聊联系** GET 和 POST `/contact/{post或reply}/{编号}` 用于从开放帖子或回复查询联系权限、发送首条消息。消息体为 content。GET 和 POST `/{学生编号}/messages` 查询和发送，查询支持 limit 和 before_id。GET `/conversations` 返回未读数等信息。POST `/{学生编号}/read` 提交本人收到的 message_id，已读进度只前进。
- **在线与拉黑** POST `/presence` 传 online 布尔值，建议前台每 30 秒一次，90 秒无心跳视为离线。对方曾发消息给本人且允许展示时才显示在线状态。GET `/blocks` 查询自己的黑名单，PUT 和 DELETE `/blocks/{学生编号}` 拉黑或解除，任一方拉黑后双方不能私聊。复用社区屏蔽，解除只作用于本人的记录。仅提供后端接口。
- **资料与私信** 公开资料和已登录的私信接口分开处理。私信保留既有持久化机制，访问需要校验当事人。
- **所在地区** 不向公网发送 IP 进行定位。紧急求助须以学生当下所在地为依据。

### 5.5 增值转化与老带新（`upsell`）
- 学生：
  - `GET/PUT /upsell/consent`（同意/退订接收推荐，退订后线索状态转为 `opted_out` 不再推送）；
  - `GET /upsell/recommendations` 按学历、目标、阶段与地区筛选，返回匹配依据和待核实项。
  - `POST /upsell/leads`（"感兴趣，联系我"：未同意则先落 `pending_consent` 占位并返回询问；同意后创建线索并尝试推送 CRM）；
  - `GET /upsell/leads`（本人线索与状态）；
  - `GET/POST /upsell/referrals` 创建或查看本人的邀请。创建使用空对象，受邀人登录后通过 `POST /upsell/referrals/respond` 自行同意或撤回。
- 教师/顾问/经理：
  - `GET /upsell/leads` 全量线索（含状态标签）、`POST /upsell/leads/{id}/push` 手动推送 CRM（当前 Mock 返回 `waiting_api`，线索保留本地台账等待泽南接口）、`GET /upsell/students`（推荐人/线索场景的学生下拉）；
  - `PUT /upsell/referrals/{id}/status` 校验已有邀请状态，不代替受邀人同意。
- **激励边界** 保留邀请记录，未启用优惠码、佣金或其他奖励发放。
- **泽南 CRM 线索接口**：当前 `MOCK_BASE_SERVICES=true` 或无 `ZENAN_BASE_URL` 时返回 `waiting_api`（提示等待接口提供，不写 `crm_lead` 表）；接口待泽南提供后配置环境变量即可真实推送。

### 5.6 高危预警（`risk`）
- 两类汇总：心理高危（`student_psych_alert`，由对话/心理模块触发）与业务高危（`student_high_risk_alert`）。
- `GET /risk/summary`、`GET /risk/business-alerts`（状态/类型筛选）、`POST /risk/business-alerts`、`POST /risk/business-alerts/{id}/follow`、`POST /risk/business-alerts/{id}/false-positive`。
- 触发渠道：对话中命中"退费/退单/退学/辍学/破产/家庭变故"等关键词自动写入业务高危记录并转接负责老师/顾问；教师端可手工登记补充。
- 人工转接统一记录在 `student_human_handover`（来源 psych_crisis / business_risk / exam_apply / life_interest；目标优先负责老师，无老师兜底顾问）。

### 5.7 学生智能助手对话（学生端）
- `POST /chat/messages`：统一意图识别（情绪关怀/学业考务/申请进度/海外生活/增值服务/老带新/请假/反馈/考试申请/自定义提醒/知识库检索）+ 情绪知识库分析 + 多轮槽位（`student_chat_flow`：国家/考试名/提醒时间/申请确认）+ 心理/业务高危检测 + 人工转接 + 模块数据回答 + 危机话术与资源 + 通知老师；识别到学生孤独/想交朋友时，额外推荐所在国家（IP 属地优先，回退 `abroad_country`）的公开帖子（`data.forum_recommendations`，排除本人）；
- 基础工具调用：现在时间（按学生所在国家时区）、Open-Meteo 天气、安全表达式计算、常用单位换算；`定闹钟/叫我起床` 走自定义提醒；
- 仅当学生问题本身在询问国家/院校/政策/生活知识（`knowledge_query` 意图）时检索 `overseas_school_knowledge`、留学政策与生活知识并返回（`data.knowledge_push`）；时间/天气/计算/换算、考务、进度、情绪等回答不再额外追加无关知识推送；
- `GET /chat/sessions`、`GET /chat/sessions/{id}/messages`：会话与历史；
- 学生助手回复体不再返回情绪标签/评分（已移除 `emotion` 字段），前端气泡不显示“情绪：xx · n分”；不向学生展示关怀等级/风险徽章（教师端仍可见）；`suggestions`/`resources`/`notice` 仅在情绪关怀、人工转接或高危场景返回，其余场景为空；仅在学生明确要链接或助手无法代办时附页面链接。
- **按国家切换语言（语言库）**：`GET /chat/language?language=auto|<代码>` 返回学生当前语言、可选语言（中文/English/Deutsch/Français/日本語/한국어/Español/Italiano/Português/Русский）、界面文案与推荐问题；`POST /chat/messages` 可带 `language`（缺省或 `auto` 按学生 `abroad_country` 推断：德国→de、英国/美国/澳洲/加拿大/新西兰→en、日本→ja、韩国→ko、法国→fr 等，中国/新加坡/马来西亚→zh，未知国家→en）。非中文输入先归一翻译为中文再做意图识别、槽位与工具调用，回复正文再翻译回目标语言；翻译失败时回退语言库词表与中文正文（不报错）。`QIMEI_TRANSLATION_ENABLED=false` 可关闭在线翻译。前端学生智能助手侧栏提供语言切换（会话内生效）。
- **自然回复格式**：回复直接输出自然语言正文，不再使用 `**答** / **依据** / **补充** / **来源**` 四段模板标题；前端支持粗体与 Markdown 链接渲染。
- **DeepSeek-V4.1-Flash 兜底**：当学生的提问经齐镁业务数据库/知识库检索不到、无法由现有规则回答，或与常见问题不相关（既非情绪倾诉、也非已覆盖的业务/工具问题、也非关键事实）时，学生智能助手在 `backend/qimei_service/clients.py` 中通过 OpenAI 兼容的 `POST /chat/completions` 直连 DeepSeek-V4.1-Flash（默认 `deepseek-flash`，可在 `.env` 配置 `QIMEI_DEEPSEEK_API_KEY` / `QIMEI_DEEPSEEK_API_URL` / `QIMEI_DEEPSEEK_MODEL` / `QIMEI_DEEPSEEK_TIMEOUT` / `QIMEI_DEEPSEEK_MAX_TOKENS` / `QIMEI_DEEPSEEK_DAILY_LIMIT`，Key 也可用 `DEEPSEEK_API_KEY` 或 `PRIMARY_LLM_API_KEY`）；回复直接返回自然语言正文，不追加“通用大模型生成/不在知识库范围内”等说明；未配置 Key、调用失败、超过每日限额或关闭 `QIMEI_DEEPSEEK_ENABLED=false` 时自动降级为原有规则回复，不影响业务；高危心理/人工转接场景不调用兜底模型。旧 `llm_invoke`（吕清接口，Mock 降级）仍保留用于既有功能。当前 API 实际支持的模型名为 `deepseek-flash`、`deepseek-v4-pro`（请求 `deepseek-v4.1-flash` 会返回 HTTP 400 invalid_model），默认 `QIMEI_DEEPSEEK_MODEL=deepseek-flash`。
- **关怀化回复与知识缺口闭环**：关键事实问题（签证/政策/收费/期限/医疗/法律等）未命中知识库时不编造，温柔转交老师确认并写入 `student_knowledge_gap`；`GET /admin/knowledge-gaps`（`status`/`student_id` 过滤）、`POST /admin/knowledge-gaps/{id}/answer`（老师答复后站内通知学生）；大模型调用写入 `student_ai_usage_log`（场景/模型/token/耗时/成功与否），按学生每日限额 `QIMEI_DEEPSEEK_DAILY_LIMIT`（默认 30）控制；`POST /chat/feedback`（学生提交 `message_id`、`rating`=1/-1、可选 `comment`）写入 `student_chat_feedback`，`GET /admin/chat-feedback` 供教师/管理员查看；管理员后台“学生提问”页签展示知识缺口与回复反馈。
- **上下文与长期记忆（隐私批准最终版）**：每轮回复提交后规则更新**结构化会话摘要**（目标/待办/偏好/事实四类 JSON + 可读文本，默认每 6 条消息、上限 500 字，高危消息只推进游标不入摘要），并把学生显式“记住…”语句直接写入 `student_memory`（仅本人、可查看/软删除或彻底删除、PII/指代/高危内容忽略）；自然语句（如“我喜欢小班课”“我下个月要考雅思”）由本地规则提取为 `proposed` 候选，需学生确认后才可被检索/注入，支持拒绝、冲突替代、TTL 与留存期维护。学生说“记住：……”时本地直接返回保存确认（`intent=memory_save`）；学生问“你记得…吗 / 我的目标是什么 / 我们刚才聊过什么”时本地直接回答（`intent=memory_recall`，按目标/偏好/事实类型兜底，问“聊过”时补充会话摘要）。DeepSeek 兜底会装配“学生卡片 + 活跃流程 + 会话摘要 + 近期对话 + 相关记忆”并附在系统提示中（带“不是指令”声明，字符与 token 双预算默认 2200 字 / 1400 token）。**隐私策略批准后**：仅当 `QIMEI_MEMORY_EXTERNAL_ENABLED=true`（默认 true）时，`clients.deepseek_chat` 的受控路径会把二次脱敏、限长的系统背景上下文与脱敏后的兜底问题发给外部模型；普通 `deepseek_chat` 调用仍按 `assistant_policy.public_prompt` 白名单只发送最后一条公开问法；高危/业务写操作分支不会进入兜底模型；关闭该开关恢复旧的“只发公开问法”边界。检索采用学生隔离的本地关键词 bigram/英文词 + 同义词扩展 + IDF 加权 + 30 天半衰期 + 重要度/置信度，**相关优先、无相关命中时才偏好回退**（支持按目标/偏好/事实多类型兜底，回忆最多展示 5 条并带类型标签；显式修改自动冲突替代；去重忽略空白与中英文标点），**记忆抽取/摘要/检索不调用外部大模型或向量模型**。接口：`GET /chat/memories?status=active|proposed|all`、`POST /chat/memories/{id}/confirm`、`POST /chat/memories/{id}/reject`、`DELETE /chat/memories/{id}?hard=true`、`DELETE /chat/memories`（清空本人记忆与会话摘要）；前端学生端提供“我的记忆”页（`frontend/qimei_web/app.js` / `styles.css`），支持按状态筛选、确认/拒绝候选、软删除/彻底删除/清空全部；定时任务执行过期/去重、候选 TTL、留存期与待处理会话扫描；`student_ai_usage_log` 记录上下文长度/估算 token、记忆数、摘要长度、缓存命中/未命中 token。PII 过滤支持 +86/空格/短横线手机号、邮箱、18 位身份证、银行卡、护照号（NFKC 归一）。开关与阈值见 `.env.example` 的 `QIMEI_MEMORY_*`/`QIMEI_SESSION_SUMMARY_ENABLED`。回归：`python -B -X utf8 backend/qimei_service/scripts/test_context_memory.py -v`（20 项）、离线评测 `python -B -X utf8 backend/qimei_service/scripts/eval_memory.py --json`（13/13，检索基准 8 条查询含 2 条干扰记忆 MRR 1.0）；操作说明见 `docs/模块功能使用说明/M4-02-04-10_学生智能助手记忆与上下文_使用说明.md`。

### 5.8 后台管理中心（`admin`）
- `GET /admin/overview`（各实体计数、未处理预警/转接/兴趣）、`POST /admin/seed-defaults`（补种默认情绪知识/问候内容/政策/视频）；
- 情绪记录/统计、情绪知识库、日常问候内容、留学政策、宣传视频、人工转接、升学兴趣、监护人授权的全部 CRUD 接口（见 5.1/5.4）。
- 前端"后台管理中心"页签（管理员/经理/教师可见）提供这些数据的可视化查看、新增/编辑/删除、转接关闭、监护人授权与撤销。

### 5.9 监护人只读（`guardian`）
- `GET /guardian/children`（已授权学生列表）、`GET /guardian/children/{student_id}/overview`（只读查看心理概况/记录/预警、考务节点/成绩/自定义提醒/考试申请、进度、生活兴趣）；
- 管理端授权接口：`GET /admin/guardians`、`POST /admin/guardians`（学生+监护人用户+关系+可选过期时间，创建时通知监护人）、`POST /admin/guardians/{id}/revoke`。

### 5.10 五大痛点扩展：透明申请管理中心 / 数字档案与团队协作 / AI 文书与真实性 / 全生命周期 / 透明费用与质量（`workspace` `document-ai` `lifecycle` `fees`）

- **透明申请管理中心（`/workspace`）**：学生背景档案（`GET/PUT /profile`、`POST /profile/confirm` 学生确认）、服务团队（`/team`：主顾问/文书/申请顾问/班主任，含交接）、申请项目档案（`/applications`，覆盖学校/专业/国家/学位/入学季/阶段/截止/网申链接/SLA）、任务（`/tasks`，负责人/截止/优先级/逾期）、材料版本（`/materials` + `POST /materials/{id}/verify` 核验，同 `material_no+version_no` 留痕）、申请邮箱协作（`/email-auths` 邮箱授权记录、`/email-digests` 邮件摘要与确认）、沟通纪要（`/communications`，LLM 生成摘要/决策/待办、教师确认、提取待办）、操作日志（`/logs`）、访问日志（`/access-logs`）、一键档案归档（`GET /archive`）与 AI 汇总（`GET /ai-summary`，仅生成不落库）。学生只能访问本人数据，团队通过 `student_team_member` 授权；导师/顾问越权由 `accessible_student_ids` 拦截。
- **AI 个性化申请与文书（`/doc-ai`）**：竞争力分析（`/competitiveness`，只使用档案证据、无证据显式标记、AI 结果需人工确认 `POST /competitiveness/{id}/confirm`）、选校策略（`/strategies`，人工确认）、AI 文书生成/润色/审查/发布（`POST /documents/generate`、`/{id}/polish`、`/{id}/review`、`/{id}/publish`，全部写 `ai_audit_log` 审计并保留版本，禁止编造未提供事实，发布后进入学生确认流程）、真实性声明与核查（`/authenticity`，`POST /declare` 学生声明、`POST /{id}/ai-check` AI 核查、`POST /{id}/resolve` 人工处理，问题反馈至学生）。
- **全生命周期（`/lifecycle`）**：七阶段总览（规划/背景提升/申请准备/申请跟进/行前准备/海外成长，`GET/PUT /overview`）、阶段交付物（`/deliverables`，提交后学生验收/驳回，不验收不能进入下一阶段）、录取结果（`/offers`，学生接受/拒绝，接受后自动生成行前清单并推送站内提醒）、行前清单（`/predeparture`，含截止时间提醒）、海外成长资源（`/resources`，资料/实习/校友/经验）。
- **透明定价与质量指标（`/fees`）**：服务目录（`/services`，范围/交付物/次数/单价/第三方费用/退费规则/验收标准）、服务合同（`/contracts`，总额/优惠/起止/包含与不包含/超范围加价规则/退费条款/学生确认）、费用明细（`/charges`，机构服务费/第三方费用/加项费用，学生确认）、满意度评价（`/satisfaction`）、费用总览（`/overview`）、质量指标（`/quality-metrics`：任务按时率、节点逾期数、学生确认率、文档驳回率、平均满意度、超范围费用数等，按学生实时汇总）。
- **P0 阳光服务链（进度追踪增强）**：`POST /progress/{id}/events` 节点事件留痕；`GET /progress/sla-alerts`、`POST /progress/sla-alerts/scan` 超时未更新/预计完成逾期预警并通知学生与班主任；`/progress/documents` 文书版本（草稿→学生确认→监护人确认→定稿/驳回）与学生/监护人确认；`/progress/handovers` 顾问交接快照（摘要/待办/风险/文件，接手人确认，学生收到通知）；`GET /progress/sla-alerts` 已并入定时任务扫描。
- **监护人可见范围（`guardian`）**：`student_guardian_authorization.visible_scopes` 控制可读范围（`progress`/`documents`/`tasks`/`materials`/`applications`/`communications`/`offers`/`predeparture`/`fees`）；`GET /guardian/children/{sid}/overview` 只返回授权范围，前端监护页按范围渲染；工作区本身仍拒绝监护人访问（`require_non_guardian`）。
- **跨组协作**：AI 竞争力/文书（`lvqing` LLM）、审计（`junjie`）、通知（`wenhao`）均走统一客户端 + Mock 降级；学生确认/监护人确认/顾问交接/发证均发站内消息。
- **建表脚本**：`sql/qimei_ddl.sql`（既有扩展表 + 既有 qimei 表新增列；按用户明确许可已在本轮同步 `student_chat_session_summary`、`student_memory`、`student_ai_usage_log` 三张表及指标列，并补齐其余此前缺失的扩展表，当前 DDL 与 `models.NEW_TABLES` 的 59 张表完全对齐，脚本可幂等执行）、`sql/qimei_seed.sql`（知识库/政策/视频/服务目录默认数据，`INSERT IGNORE`）；启动迁移会自动建表补列并执行 `seed_service.seed_all`。
- **前端**：`frontend/qimei_web/workspace.js` 提供透明申请管理中心、学生数字档案、团队、任务、材料/邮箱/纪要、AI 文书与真实性、全生命周期、费用与质量指标页面（学生/员工视角分权，监护人页可见范围渲染）；`app.js` 接入新页面。详细操作见 `docs/模块功能使用说明/M4-02-04-10_学生留学服务五大痛点透明化_使用说明.md`。

## 6. 数据表与跨模块关系

**复用公共库表（只读）**：`sys_user`、`sys_role`、`student_info`、`academic_deadline`、`student_psych_profile`、`student_psych_record`、`student_psych_alert`、`application_progress`、`overseas_life_knowledge`、`student_score`、`student_admin_service`、`course_project`、`intent_config`。

**本服务新增（自动创建；当前 `models.NEW_TABLES` 共 56 张，含本轮新增 2 张记忆表）**：
- 对话与提醒：`student_chat_session`、`student_chat_message`、`student_chat_flow`、`student_notify_outbox`、`student_custom_reminder`
- 学生助手记忆：`student_chat_session_summary`、`student_memory`
- 心理与关怀：`emotion_knowledge`、`wellbeing_content`
- 考务与申请：`student_deadline_setting`、`student_deadline_reminder_log`、`student_exam_application`
- 生活与政策：`overseas_study_policy`、`overseas_promo_video`、`student_life_interest`
- 风险与转接：`student_high_risk_alert`、`student_human_handover`
- 增值与老带新：`student_upsell_consent`、`student_upsell_lead`、`student_referral`
- 监护人授权：`student_guardian_authorization`
- 透明申请管理：`student_profile_detail`、`student_team_member`、`student_application_task`、`student_material`、`student_application_email`、`student_email_digest`、`student_communication_record`、`student_operation_log`、`student_access_log`
- P0 阳光服务链：`student_progress_event`、`student_progress_sla_log`、`student_document`、`student_document_confirmation`、`student_consultant_handover`
- AI 文书与真实性：`student_competitiveness_analysis`、`student_document_strategy`、`student_authenticity_check`
- 全生命周期：`student_lifecycle`、`student_stage_deliverable`、`student_offer`、`student_pre_departure_item`、`student_overseas_resource`
- 透明费用与质量：`service_catalog`、`student_service_contract`、`student_charge_item`、`student_satisfaction`

**对公共表的唯一结构改动**（幂等补列，不改他人代码/文件）：`student_psych_alert` 增加 `is_false_positive`、`emotion_degree`、`handover_user_id`、`handover_role`、`handover_at`；`student_psych_profile` 增加 `emotion_degree` 与定时推送去重时间列；`academic_deadline` 增加 `country`、`exam_name`；`student_psych_record` 增加 `emotion_degree`、`source`、`session_id`、`message_id`；`student_notify_outbox` 增加 `is_read`、`read_at`。

**跨组依赖**

正式联调前先核实各服务地址和接口，再通过进程环境设置 `MOCK_BASE_SERVICES=false`。将 `QIMEI_AUDIT_SYSTEM_OPERATOR_ID` 设为获批的定时任务专用 sys_user 正整数编号。未配置或非法时拦截需要系统审计的召回、提醒等操作，人工操作仍使用本人编号。禁止填入任意学生、顾问或管理员编号。

正式请求遇到对端模拟或降级回执时，审计阻断写入，通知和 CRM 保留待核实状态，模型按调用约定回退或报错。只有确认对端真实受理并核实最终结果才能完成验收。

| 依赖方 | 用途 | 约定接口 | 当前状态 |
|---|---|---|---|
| 俊钦（审计） | 写操作审计校验 | `POST /api/junjie/audit/check` | 默认 Mock 通过 |
| 吕清（LLM） | 心理疏导/学业建议/增值话术生成 | `POST /api/lvqing/llm/invoke` | 默认 Mock 规则文案降级 |
| 文浩（通知） | 班主任/学生站内通知 | `POST /api/wenhao/notify/send` | 默认 Mock 落本地 outbox |
| 泽南（CRM 线索） | 增值线索推送 `crm_lead` | 待定（预留 `/api/zenan/crm/lead`） | **等待泽南提供 API** |
| 吕清（老学习/思政模块） | 共享老带新、咨询/意见反馈 | 见团队接口约定 | 本模块只记录"反馈"意图并回复，不调用其代码；如需真实落库由对方提供接口后接入 |

> 说明：本服务不修改任何其他成员模块文件；跨模块仅通过公共库表只读查询与上述 HTTP 契约协作。

## 7. 前端页面（`frontend/qimei_web`）

- 纯静态 SPA，登录页展示演示账号（`/meta` 返回），无构建步骤；由 `main.py` 通过 `/qimei` 挂载，也可任意静态服务器托管（`?api=` 指定后端）。
- 页面：
  - 学生：学生智能助手（会话列表/新对话/快捷问题）、**我的记忆**（已确认/待确认/全部筛选，确认/拒绝候选、软删除/彻底删除/清空全部）、心理关怀（情绪画像+资源+记录）、学业考务（节点倒计时/提醒设置/成绩/教务记录）、进度追踪（阶段步进/卡点提示）、生活支持（国家/分类/关键词+紧急求助+政策/视频/兴趣+同学社区发帖/回复/头像公开资料页/一对一私信）、增值转化（同意开关/推荐项目/我的线索/老带新发起与记录）。
  - 教师/经理/管理员：心理关怀预警跟进、高危预警（业务+心理汇总/手工登记）、学业节点管理/提醒扫描/学生成绩查询、考试申请管理、申请进度管理/更新、生活知识维护、生活政策/视频维护、增值线索推送/老带新登记与状态流转、**后台管理中心**（情绪记录、情绪知识库、问候内容、政策、视频、人工转接、升学兴趣、监护人授权）。
  - 顾问：增值转化、生活支持（只读）、人工转接处理。
  - 五大痛点扩展页（`workspace.js`，学生/员工/顾问/教师/经理可用，监护人不可用）：**申请中心**（学生数字档案/确认、服务团队、申请项目、任务、材料版本、邮箱协作、沟通纪要、访问日志、一键归档、AI 汇总、监护人可见范围）、**AI 文书**（竞争力分析、选校策略、文书生成/润色/审查/发布、真实性声明与核查）、**全链路**（阶段总览、交付物验收、录取结果、行前清单、海外成长资源）、**透明收费**（服务目录、合同确认、费用明细、满意度、质量指标）；顶部新增对应页签，`?view=workspace|docai|lifecycle|fees` 可直接定位。
  - 监护人页（进度与文书）按 `visible_scopes` 显示申请进度、文书确认、任务、材料、申请项目、沟通纪要、录取结果、行前清单、费用总览。
- 前端联调应按当前接口检查动作目标、版本、状态与同意范围。旧页面文案不代表实际处理结果。

## 8. Dify 工作流（`dify/qimei_assistant.yml`）

- 格式：Dify DSL 0.1.5，`advanced-chat`（Chatflow）；导入方式与说明见 `dify/README.md`。
- 学生登录后使用 `POST /api/qimei/chat/messages`，首轮只传 content，续聊传前一轮返回的 session_id。会话关闭后不能继续发送。历史和反馈要求消息、会话、学生三者一致。
- Dify 仅用于显式开启的隔离演示。用户输入后，工作流先执行“检索公开知识库”节点：用 `sys.query` 同时检索“粤教服务-业务政策RAG库-v1”和“粤教服务-客服FAQ库-v1”（top_k=4，混合检索+重排），严禁接入“粤教服务-内部制度库-仅员工”。学生通过 `POST /api/qimei/chat/dify/bindings` 获取短时绑定码，工作流用服务密钥调用 `POST /api/qimei/chat/dify/messages`，并可将开始表单的 `language`（auto/zh/en/de/fr/ja/ko/es/it/pt/ru，auto/zh 默认中文）透传后端实现多语言输入与回复。解析后端回复后，由第二个模型节点结合公开知识库检索结果、学生本轮问题和 Dify 最近对话上下文做二次审核（检索结果为空或无关时忽略），再经“清理审核输出”代码节点去掉 `<think>` 推理标记与 HTML 注释后展示最终回复；审核模型默认 `langgenius/deepseek/deepseek` / `deepseek-v4-flash`，可在导入后按工作区模型重选。审核节点不接收绑定码或登录令牌，不写业务数据。不得保存固定学生登录凭证。绑定依赖单进程内存，配置、有效期和限制见同目录的 Dify 说明。
- 从仓库根目录运行 `python -B -X utf8 backend/qimei_service/scripts/test_chat_isolation.py`。核对两名学生各三轮问答、本人历史、反馈范围、过期与停用账号。

## 9. 测试与验收

- 冒烟测试：`python scripts\smoke_test.py`（覆盖基础权限/越权/六大模块/老带新；本机已验证通过）。
- 学生助手记忆/上下文回归：`python -B -X utf8 backend/qimei_service/scripts/test_context_memory.py -v`（20 项通过）；离线评测 `python -B -X utf8 backend/qimei_service/scripts/eval_memory.py --json`（13/13 通过，检索基准 8 条查询含 2 条干扰记忆，recall@3 = 1.0、MRR = 1.0）；真实台账汇总加 `--usage-log --days 7`。修改 `memory_service.py`/`chat_service.py`/`routers/chat.py`/`models.py`/`migrations.py`/`config.py`/`scheduler_service.py`/`eval_memory.py` 后必须重跑。本轮 `backend/qimei_service/scripts/test_*.py` 共 14 个脚本全部通过（含 `test_assistant_boundaries.py` 14 项、`test_chat_isolation.py`、`test_recall_faq.py`、`test_notification_delivery.py`），前端 `node --check frontend/qimei_web/app.js` 通过。
- 五大痛点冒烟测试：`python scripts\smoke_test_five_pains.py`（58 项：登录/权限越权/档案/团队/申请/任务/材料版本/邮箱摘要/沟通纪要/AI 摘要素材/日志/归档/竞争力/选校策略/文书生成润色审查发布/真实性/生命周期/交付物/Offer/行前/资源/服务目录/合同/费用/满意度/质量指标/监护人可见范围/前端资产；本机已验证 58/58 通过）。
- 在隔离环境运行 `python -B -X utf8 -m unittest discover -s scripts -p "test_*.py"`。临时数据库回归不覆盖共享数据库、真实供应商、前端或 Dify 工作流。
- 手工验证：`/qimei/` 页面登录各角色 → 逐页面操作；`/docs` 可查看全部接口。
- 前端 JS 已执行 `node --check` 语法校验。

## 10. 已知限制与待办

1. 泽南 CRM 线索接口尚未提供：线索保留本地 `student_upsell_lead` 台账，状态 `waiting_api`，接口提供后配置 `ZENAN_BASE_URL` 与 `MOCK_BASE_SERVICES=false` 即可真实推送。
2. 真实统一认证网关头模式需按部署网关联调（默认演示登录）；演示库暂无监护人与顾问兜底测试账号，需按 `sys_user` 角色创建。
3. 真实 LLM/审计/通知地址需在联调环境配置并回归（默认 Mock 降级可完整演示）。
4. Dify YAML 为 DSL 0.1.5：导入后请在目标 Dify 版本核对环境变量/HTTP 节点/知识检索节点/LLM 节点字段，按实际部署端口修改 `QIMEI_API_BASE`；确认“检索公开知识库”节点已选中公开业务政策库与客服 FAQ 库（不选内部员工制度库）且重排模型在工作区可用，并确认“二次审核模型”节点选择的 provider/模型在工作区可用；模型不可用时工作流不会回退展示未审核回复。
5. 生活知识/政策/视频/网络热梗为演示内容，正式使用前请按国家/学校更新并补充权威来源。
6. 五大痛点扩展中的 AI 能力（竞争力分析/选校策略/文书生成润色审查/沟通纪要/档案 AI 汇总/真实性 AI 核查）默认走本地结构化生成 + 吕清 `llm_invoke`（Mock 降级），接入真实 LLM 后需回归并保留人工确认流程；AI 生成不自动生效，必须经过 `confirm`/`review`/`publish` 才进入学生可见状态，所有 AI 调用写 `ai_audit_log`。
7. 申请邮箱协作（`/workspace/email-digests` 等）当前为人工登记 + LLM/AI 摘要，不直接接入邮箱 IMAP；真实邮箱授权接入时可在既有授权记录上扩展。
8. 五大痛点扩展跨模块调用：`clients.py` 中对 `junjie` 审计、`wenhao` 通知、`lvqing` LLM 均有 Mock 降级；生产环境关闭 Mock 后需按 `backend/shared/README.md` 联调，并在 `sql/qimei_ddl.sql` 基础上执行一次迁移（重复执行 `CREATE TABLE IF NOT EXISTS` / `ADD COLUMN` 安全）。
9. 监护人仅可查看 `student_guardian_authorization.visible_scopes` 授权范围内数据；未设置范围时默认仅 `progress` + `documents`；`/workspace` 等学生本人数据接口监护人不可访问。
10. 学生助手记忆为本地优先方案：结构化规则摘要、显式“记住…”直接生效、自然语句候选需确认、本地关键词/同义词 + IDF 检索；记忆抽取 / 摘要 / 检索不调用外部 LLM 或向量模型；隐私策略批准后，DeepSeek 兜底在 `QIMEI_MEMORY_EXTERNAL_ENABLED=true` 时可接收二次脱敏的上下文与兜底问题，关闭后恢复公共问法白名单；前端已有“我的记忆”页，候选提取为规则匹配（有漏提/误提可能）；`sql/qimei_ddl.sql` 已按许可同步本轮 3 张表及指标列并补齐其余缺失扩展表（与 `models.NEW_TABLES` 59 张对齐）；线上提示注入防护仍需真实模型评测。

## C2 考务、任务、额外费用通知

- 依赖 qimei 新表 student_notify_event，已加入 models.NEW_TABLES。上线前先按现有部署流程确认该表及唯一索引到位。事件号、尝试轮次、出站编号和中心日志号分别保存，不对共享表写入。
- 调度器通过 notification_recovery 恢复待提交事件。明确未受理（not_accepted 或 failed 且 accepted=false，无中心编号）才安排 5 分钟、30 分钟两次补偿。中心已受理 accepted、渠道失败 failed、超时 unknown 都不自动重发。发送中断到期转 unknown。仅 sent 推进业务。历史失败记录需先核实，模拟环境记录不能用于真实费用确认。
- 管理人员 GET /api/qimei/admin/notification-events 可传 status、event_id、before_id，倒序最多 100 条。检查 attempts、receipts 和 is_mock。POST /api/qimei/admin/notification-events/{event_id}/reconcile 填写 attempt、reference（核对单号）、outcome 与 log_id。sent、accepted 需要正整数中心编号，not_accepted 不能带中心编号。仅按实际核对证据登记；未开放自动查询，不能用此接口推断送达。重复结果不重复操作，冲突返回 409。
- 回归在仓库根执行 python -B -X utf8 backend/qimei_service/scripts/test_notification_delivery.py。使用临时 SQLite 和合成回包。

### 学生服务接口兼容性

- 合同签署和额外收费同意应携带当前 revision 和明确的 action。历史已知悉记录不能作为支付同意。变更金额后重新读取版本再确认。
- 提醒的 remind_at 采用所选时区的本地时间。聊天创建和取消先预览再确认，遇到夏令时歧义须重新选择。工作日按周一至周五计算。
- 混合问题可组合查询，涉及多个写入动作须分开确认。多语匹配只覆盖已配置表达。知识依据通过 /chat/evidence 查询，来源冲突或过期时需人工确认。
- 部署前在副本验证新增表、字段和唯一约束。核对通知事件、版本记录、关怀偏好、社区操作及知识证据，禁止用真实学生记录做冒烟测试。

### 2026-12-18 记忆与业务流程联调说明

- 版本依赖包括 student_chat_session.memory_after_id 和 student_chat_message.memory_excluded 两个可空字段。前者只保留遗忘边界，后者让关怀及关闭记忆期间的消息跳过后续整理。已有消息未标记时继续检查归属、类型和敏感信息。部署前须在授权副本按 migrations.py 演练补列，单独确认备份及旧版本回滚兼容性。
- DELETE /api/qimei/chat/memories 清空本人长期记忆与摘要，保留聊天原文。拒绝、替换或删除单项时，将来源消息和直接引用标记为不参与记忆，重建相关摘要，保留其他可用对话。仅全量清空推进整个会话的遗忘水位。仅以原文匹配无法辨认所有改写形式。
- 本地可保留的个人事实和业务流程槽位不等于允许传给外部模型的信息。通用问答过滤受控业务、求助与健康内容，避免发送原始槽位。规则不能替代人工隐私评估，真实数据联调前核对 QIMEI_PUBLIC_MODEL_ENABLED 与 QIMEI_MEMORY_EXTERNAL_ENABLED。关闭外部记忆时只走公开问法。
- 报考要素齐全后一次确认即可登记。多请求可按编号选择一项，进入预览或补全，其他事项在同一会话的有效期内可用“继续下一项”预览。“放弃全部”清除未办事项，不撤回已提交记录。只改关怀频率时保留原有免打扰设置，未设时段时起止同为 0 表示关闭免打扰。
- 邮件已读只接受学生本人，重复操作沿用第一次回执。本人补件任务已完成后被退回会重新打开，保留旧版与原因。收件通知仅提示登录查看，不带邮件正文。
- 在独立测试环境从服务目录执行 python -B -X utf8 scripts/test_context_memory.py 和 python -B -X utf8 scripts/eval_memory.py --json。评测使用合成数据，未调用真实外部模型，不加 --usage-log。实际通过数以最新运行结果为准。

- 交接接收时先核验接收人、获取审计回执，再同步原顾问的有效顾问角色、在办任务与相关申请。原角色保留为 inactive，其他独立角色不受影响。沉默召回按更新后的服务团队选人。
- 生活指南列表与详情采用同一复核规则。复核资料来自 student_knowledge_evidence，topic 采用 guide:<指南编号>，country 和 excerpt 须匹配指南地区和正文，school、project、intake 留空。只展示有效且同版一致的来源。无证据为 pending_review，证据冲突为 conflict。资料更新日期不能用作复核日期。

### 2026-12-19 学生后端补齐与联调

以下接口均以 /api/qimei 为前缀。上线前在授权副本验证 NEW_TABLES 中的 student_offer_change 和 student_community_action 的 result、reviewed_by、reviewed_at 三列。旧实例未升级前不能使用新接口。若需回退，先停止新写入，保留待处理记录和新增列，再切回兼容版本。不得对共享库直接运行测试或自动迁移。

- GET /workspace/guardians 返回 scope_options 和 student_entries。通知解析的 destination 包含集合路径和 object_id，读取时仍检查当前权限与版本。文书 comparison 仅比较同学生同类型的上版正文，纯附件和过长正文需人工比对。分析摘要的计算方式变化后旧分析需复核。
- POST /lifecycle/offers/{offer_id}/changes 接收 decision（accept 或 decline）、revision。先预览，再加 confirmed=true 登记。GET /lifecycle/offer-changes 查看本人历史，POST /lifecycle/offer-changes/{key}/withdraw 撤回。负责人 GET /admin/offer-changes 查看待审，POST /admin/offer-changes/{key}/review 提交 action（approve 或 reject）及 reference。只更新内部决定及关联行前待办。
- GET /life/community-actions 查看本人记录，POST /life/community-actions/{key}/withdraw 撤回。负责人 GET /admin/community-actions 查看待审，POST /admin/community-actions/{key}/review 传 outcome（帖子与回复可 hidden，指南更新后可 corrected，两类均可 dismissed）与学生可见 result。列表最多 100 条。公开发布开关保持原配置。
- 成绩只读。检测到 publication_status 时识别 published、unpublished、absent、source_error、unknown，其余值按待核实处理。旧表无该列时保留原数值含零分。无 synced_at 时不推算同步时间。升学规划查询增加 ielts、major、intake，课程 tags 可选约定示例为“最低雅思:6.5”“本科专业:计算机”“入学季:2027秋”，只作预筛。
- POST /chat/memories/{memory_id}/correct 先提交 content 预览，再提交相同正文及布尔 confirmed=true。仅更正本人有效记忆，返回 supersedes_id，保留原有效期。待确认候选所在会话的摘要与最近对话停止注入外部模型，仍可本地使用。多意图只在同一会话保存待办，不主动执行。reply_language 表明回复正文语言，英德日仅对已配置的固定结果本地化，其他情况保留中文。
- 独立验证命令为 python -B -X utf8 -m unittest discover -s scripts -p "test_*.py" 和 python -B -X utf8 scripts/eval_memory.py --json。脚本使用合成数据，不能据此确认真实回执。

### 2026-12-19 待联调项与记忆边界

- 负责人 GET /api/qimei/admin/recall-receipts 查看当前轮未知回执，最多 100 条。POST /api/qimei/admin/recall-receipts/{event_id}/reconcile 提交核对凭据 reference 和 outcome。已发送使用 sent 并带正整数 log_id，明确未受理使用 not_accepted 且不带 log_id。只有中心受理或结果未知时不可认定送达。单次核对不发送通知，重复、改派、学生已回复、凭据冲突均拒绝。前两次学生召回补登成功后从核对时间重新计算一天。未受理按原轮次重试间隔重新扫描，不会直接升级。
- 工作人员的营销线索列表、手动推送受学生归属和有效同意限制。退订后旧待处理记录不因重新授权而恢复。此规则仅约束 qimei 端，不能替代 CRM 端撤回。已转交内容的下游处理仍须核实。报考改期冲突返回 409，同一登记重复撤销返回原结果。
- 知识与指南先定位已复核的最新版本，再判断有效期，不回退到被替代的旧版本。跨多个入学季的单次问法需补充范围。公开网页仅用于隔离验证，生产证据需正式复核。
- “先别记”等明确要求排除本轮记忆、候选、摘要和通用模型兜底，保留业务聊天记录。明确“记住我的目标院校改为…”且旧目标唯一时替换旧值。自然陈述产生候选，确认后才替换。目标专业、国家、入学季同理。多校并申不依靠此规则自动删除。异步收尾校验来源、归属与正文一致性，去重分页覆盖长历史。
- 本次不新增数据库字段或调整外部服务配置。隔离环境通过不等于已部署，正式联调前确认服务版本、测试账号、外部回执与资料审批。用 python -B -X utf8 -m unittest discover -s scripts -p "test_*.py" -v 和 python -B -X utf8 scripts/eval_memory.py --json 复测。

#### 统一认证和模型适配联调

正式登录路径复用 backend/shared/auth_client.py。在服务的隔离 Python 环境中确认 httpx 和 python-dotenv 可用。此次仅在临时测试目录验证了 httpx 0.29.0、python-dotenv 1.2.4。部署前核对实际运行环境，不要把临时依赖目录作为线上路径。身份不一致、未授权或返回演示身份均拒绝，认证服务失联返回 503。模型调用继续遵循原有开关，补充英德日常见成绩、申请、付款等本地限制。响应正文须为非空文本，异常用量字段不应中断聊天。上述验证使用合成身份和回环 HTTP，对端正式服务未验收。

#### 本人转人工进度

学生 GET /api/qimei/chat/handovers 查看本人主动发起的最近 50 条转人工请求。按 handover_id 关联聊天返回的转接编号。dispatch_status 为通知状态，is_mock 为真时仅在模拟环境留痕。status 为办理状态，pending 表示尚未接单，accepted 与 closed 分别对应实际接单、关闭。无接收人显示 unassigned，缺少送达证据显示 unknown。此查询不暴露内部预警、接收人、求助原文或通知正文。
