# 留学服务机构 AI 系统｜俊钦负责模块技术架构与实施设计文档（团队融合版）

> **文档状态**：已对齐 `mg_study` 团队开发总纲（[docs/TEAM_DEV_GUIDE.md](../TEAM_DEV_GUIDE.md)），核心模块已完成开发验证并进入跨组对接准备阶段<br>
> **适用范围**：俊钦认领任务（`M0-05` 集成适配层/网关/微信、`M3-08` 学生业务综管、`M4-01` 请假审批、`M4-03` 售后工单、`EX-02` 读库清洗脱敏、`backend/gateway` 统一网关、`backend/shared` 公共鉴权客户端与前置鉴权 Dify 底座）<br>
> **技术栈**：MySQL 8.0（35 张表基线 + 4 张本地扩展表）+ Dify Workflow + Python FastAPI（`gateway:8000` + `junqin_service:8001`）+ Web 工作台（`frontend/junqin_web/`）+ 微信端（`frontend/wechat_app/`）<br>
> **安全红线**：本设计文档及所有受 Git 追踪的文件**严禁写入真实数据库密码、Dify 账号密码或 API Key**；所有敏感配置仅存放于 `.gitignore` 忽略的本地 `.env` 文件中。

---

## 一、目标、非目标与反目标

### 1.1 目标（Goals）
1. **全面融入 `mg_study` 团队工程基线**：统一网关跑在 **`8000`** 端口、俊钦服务跑在 **`8001`** 端口、全接口统一为 **`/api/junqin/*`** 与 **`{"code": 0, "message": "ok", "data": ...}`**，共享 35 表数据库与统一测试账号体系；向全队输出可复用的网关、Python 鉴权客户端与 Dify 鉴权工具。
2. **Demo 可演示且具备持续演进能力**：完整跑通“学生请假申请 → 班主任审批 → 回调通知与销假”、“学生投诉提交 → AI 摘要分类 → 老师跟进结案 → 回调通知与评价”、“老师成绩录入/修改（带二次确认与审计）”、“请假/投诉超时扫库自动催办与 `todo_item` 联动”、“`M0-05` 外部系统故障注入与自动重试对账”。
3. **跨组接口零阻塞与规范联调**：审计（`junjie:8005`）与通知（`wenhao:8004`）严格遵循团队 `MOCK_BASE_SERVICES=true|false` 开关与接口契约；`false` 时不越权直写他人表，`true` 时走本地闭环演示并打印 `[MOCK]` 日志。
4. **绝对隔离与零冲突协作**：严格限定在俊钦专属目录与个人交付文件（`backend/gateway/`、`backend/shared/`、`backend/junqin_service/`、`frontend/junqin_web/`、`frontend/wechat_app/`、`dify/junqin/`、`docs/junqin/`、`sql/junqin_ddl.sql`、`sql/junqin_seed.sql`、`docs/模块功能使用说明/` 对应卡号文档）开发；除经全队同步合入 `dev` 的公共鉴权与网关配置外，不修改公共只读文件（`.gitignore`、`.env.example`、`docs/db_init.sql`、`docs/db_seed.sql`、`sql/base_sql`、`sql/base_seed`、`sql/readme.md`）或队友目录。

### 1.2 非目标（Non-Goals）
- 不实现队友认领的业务模块（`M1`、`M2`、`M3` 其余员工功能、`M4` 心理/考务/进度/生活/增值、`M5` 智能报告），仅在前端预留入口及在网关预留路由代理。
- 本阶段不对前端 UI 进行复杂重构或视觉重做，仅做 `/api/junqin/*`、响应体解包、权限显隐裁剪与 `frontend/wechat_app/` 目录迁移的轻量适配（后期会统一重新设计一版风格一致的 UI）。
- 不在 MySQL 中创建物理外键（`FOREIGN KEY`），关联关系在 FastAPI 应用层维护。

### 1.3 反目标（Anti-Goals）
- 私自修改 `.gitignore`、`.env.example`、`docs/db_init.sql`、`docs/db_seed.sql`、`dify/knowledge/` 或队友目录。
- 过度防御性编程或脱离团队契约的冗余封装；保留清晰适度的参数校验、状态机守卫与幂等控制。
- 提交 `.env`、真实密钥、个人 Agent 配置或 `.venv/` 到 Git 仓库。

---

## 二、核心融合决策总览（5 项对齐）

| 决策维度 | 最终选定方案 |
| :--- | :--- |
| **1. Git 历史与分支** | `master` 远端最新提交为 `3db4ce7`（2026-12-18 团队直接提交）；全队可复用底座（网关含 `GATEWAY_HOST`、`shared/auth_client.py`、鉴权 Dify 工具、团队协作文档及 [Git 分支迁移指南](../GIT_BRANCH_MIGRATION_GUIDE.md)）已推送至 **`origin/dev`**（`183b14f`，最新已同步至 `1af36d6`）；远端无用占位分支 `origin/feat` 已清理，俊钦主力个人开发分支已规范迁移至 **`feat/junqin`**（追踪 `origin/feat/junqin`）；原 `junqin` / `origin/junqin`（`b0f905c`）已确认合并并清理删除，旧本地历史保留为 `backup/local-junqin-v1`。 |
| **2. 公共文件与个人隔离** | `.gitignore`、`.env.example`、`docker-compose.yml`、`docs/db_init.sql`、`docs/db_seed.sql`、`dify/knowledge/` **绝对零修改**；仅将全队复用鉴权契约经授权同步进 `AGENTS.md` 与 `docs/TEAM_DEV_GUIDE.md` 并推入 `dev`；个人规范与本地上下文保存在本机忽略文件中，设计文档归入 `docs/junqin/`。 |
| **3. 网关、端口与接口契约** | `backend/gateway/`（端口 **`8000`**）+ `backend/shared/auth_client.py` + `backend/junqin_service/`（端口 **`8001`**，顶层 `main.py` 与 `GET /health`）；全接口重构为 **`/api/junqin/*`** + **`{"code": 0, "message": "ok", "data": ...}`**（错误码 `4001`/`4003`/`5000`），移除 `/api/v1/*`。 |
| **4. 数据库与跨组 Mock** | 基于团队 35 表 `docs/db_init.sql` + `docs/db_seed.sql`，复用 **张明宇 / 陈顾问 / 林班主任 / 张经理 / 系统管理员** 统一测试账号；退役 `mock_audit_ai_log` 改对齐正式 **`ai_audit_log`**；跨组审计/通知受根目录 `.env` 的 `MOCK_BASE_SERVICES` 控制。 |
| **5. 微信端目录与 Dify 命名** | 公众号模拟器与移动 H5 迁入 **`frontend/wechat_app/`**（预留 `wenhao`/`lvqing` 客服渠道占位）；`dify/junqin/` 按 `<card_id>_<slug>.yml` 命名为 `M0-05_auth_verify_tool.yml`、`M0-05_pre_auth_router.yml`、`M4-01_student_workflow.yml`、`M3-08_enterprise_workflow.yml`、`M4-03_complaint_summary_workflow.yml`。 |

---

## 三、仓库目录规划（团队对齐版）

```text
EducationServiceSystem/
├── AGENTS.md                         # 团队公共 AI 规范（含公共鉴权契约）
├── .gitignore                        # [只读] 团队公共忽略规则
├── .env.example                      # [只读] 团队环境变量模板
├── .env                              # [个人忽略] 本地真实配置（MySQL/Dify/MOCK_BASE_SERVICES）
├── backend/
│   ├── gateway/                      # [俊钦维护，已合入 dev] 统一网关 (Port 8000)
│   │   ├── main.py                   # /api/<member>/* 转发 + 聚合 /health + 静态托管 Web/微信端
│   │   ├── requirements.txt
│   │   └── README.md
│   ├── shared/                       # [俊钦提供，已合入 dev] 全队复用底座
│   │   ├── auth_client.py            # verify_context / require_context 依赖（支持 MOCK 降级）
│   │   └── README.md
│   └── junqin_service/               # [俊钦独占] 业务微服务 (Port 8001)
│       ├── main.py                   # 顶层入口（导出 app，适配 uvicorn main:app --port 8001）
│       ├── .env.example
│       ├── requirements.txt
│       ├── init_db.py                # 幂等初始化（db_init -> db_seed -> 01_patch -> 02_seed）
│       ├── sql/
│       │   ├── 01_junqin_patch.sql   # 幂等增量列/索引与 4 张专属表（对齐 ai_audit_log）
│       │   └── 02_junqin_seed.sql    # 补充 5 通道连接器与超时/销假演示样本（复用团队账号）
│       ├── config/
│       │   └── wecom_portal.json     # 企微 Bot 2.0 中性菜单、六角色预设与多流程路由配置
│       ├── scripts/                  # 企微 CVM Nginx 反代、SSH 隧道与菜单同步脚本
│       │   ├── setup_cvm_wecom_proxy.sh
│       │   ├── start_local_tunnel.ps1
│       │   └── sync_wecom_menu.py
│       ├── app/                      # 分层源码（core / api(含 wecom) / schemas / services(含 wecom_portal, wecom_media) / repositories / adapters / clients / scheduler）
│       └── tests/                    # 单元与网关/契约/MySQL/Dify/企微 Bot 2.0 测试（125 passed）
├── sql/
│   ├── junqin_ddl.sql                # 团队规范增量 DDL（4 表+增量列/索引，保留 ON UPDATE 自动刷新）
│   └── junqin_seed.sql               # 团队规范幂等演示种子（5 通道+超时/投诉示例）
├── frontend/
│   ├── junqin_web/                   # [俊钦独占] Web 工作台（轻量权限显隐适配）
│   │   ├── index.html
│   │   └── assets/
│   └── wechat_app/                   # [俊钦主导] 微信公众号模拟器 + 兼容小程序/移动 H5
│       ├── index.html                # 公众号模拟器（PC 外壳 / 移动自适应，预留客服占位）
│       └── h5/index.html             # 兼容 H5 表单子页
├── dify/
│   ├── knowledge/                    # [保留] 公共知识库目录
│   └── junqin/                       # [俊钦独占 + 鉴权底座可复用] Dify DSL（<card_id>_<slug>.yml）
│       ├── M0-05_auth_verify_tool.yml        # [可合入 dev] 全队复用鉴权工具
│       ├── M0-05_pre_auth_router.yml         # [可合入 dev] 前置鉴权主路由 Chatflow
│       ├── M4-01_student_workflow.yml        # 学生端业务子工作流工具
│       ├── M3-08_enterprise_workflow.yml     # 员工端业务子工作流工具
│       ├── M4-03_complaint_summary_workflow.yml # 投诉无状态摘要分类 Workflow
│       └── README.md
└── docs/
    ├── TEAM_DEV_GUIDE.md             # 团队协作总纲（含公共鉴权契约）
    ├── db_init.sql                   # [只读] 35 张表建表脚本
    ├── db_seed.sql                   # [只读] 团队统一种子数据
    ├── 模块功能使用说明/             # M0-05 / M3-08 / M4-01 / M4-03 / EX-02 使用说明（0–9 章节）
    └── junqin/
        └── 2026-12-18-junqin-design.md
```

---

## 四、数据库、契约与核心技术边界

### 4.1 `01_junqin_patch.sql`（基于 35 表基线精简）
- **保留的幂等扩展列**（基于 `information_schema` 存储过程，全部留在俊钦独立增量 SQL 中）：
  - `sys_user`：`phone`（同步填充 `contact_info` 手机号用于登录）、`wechat_unionid`（注：`wechat_openid` 与 `wecom_userid` 已在 35 表 `db_init.sql` 原生存在）。
  - `student_admin_service`：`status` 枚举追加 `'returned'`、`return_time`、`cancel_reason`、`timeout_reminded_at`、`remind_count`、`idempotency_key`、`version`、联合索引 `idx_jq_leave_due`。
  - `student_feedback_ticket`：`attachment_urls`、`summary_source`、`resolved_time`、`due_time`、`escalated_level`、`last_reminded_at`、`idempotency_key`、`version`、联合索引 `idx_jq_ticket_due`。
  - `student_score`：`remark`、`idempotency_key`、`version`。
  - `notification_log`：35 表 `db_init.sql` 已补全 `target_url`、`wecom` 渠道、`retry_count`、`next_retry_time`、`send_time`，仅做必要兜底检查。
- **保留的俊钦专属新表（4 张）**：`sys_auth_sms_code`、`sys_auth_session`、`integration_connector_config`、`integration_sync_log`。
- **移除**：不再创建 `mock_audit_ai_log`，统一使用 35 表自带的 `ai_audit_log`。

### 4.2 统一账号与演示数据（`02_junqin_seed.sql`）
- 直接复用 `docs/db_seed.sql` 中的团队测试账号（由 `init_db.py` 幂等补全可用演示密码哈希及 `phone` 字段）：
  - **学生**：`stu_zhangmingyu`（张明宇，`student_id=1`，`13900000001`，班主任 `teacher_lin`），另保留 `stu_lixinyi`、`stu_wanghaoyu`
  - **顾问**：`sales_chen`（陈顾问，`user_id=4`，`13800000004`）
  - **班主任**：`teacher_lin`（林班主任，`user_id=3`，`13800000003`）
  - **部门经理**：`manager_zhang`（张经理，`user_id=2`，`13800000002`）
  - **管理员**：`admin`（系统管理员，`user_id=1`，`13800000001`）
- 幂等补充用于演示“请假超时提醒 / 销假 / 投诉催办 / 结案评价 / 5 通道连接器”的增量样本数据，不与 `db_seed.sql` 已有主键冲突。

### 4.3 接口契约与跨组降级
- **网关 `backend/gateway/`（Port `8000`）**：
  - `GET /health`：返回网关及上游各成员服务探测状态（非阻塞短超时）；
  - `/api/junqin/*`、`/api/zenan/*`、`/api/lvqing/*`、`/api/wenhao/*`、`/api/junjie/*`、`/api/qimei/*`：按配置端口转发，上游未启动时返回标准结构 `{"code": 5000, "message": "upstream unavailable", "data": ...}`；
  - 静态托管 `/junqin_web` 与 `/wechat_app`，`/` 重定向 `/junqin_web/`。
- **业务服务 `backend/junqin_service/`（Port `8001`）**：
  - `GET /health` -> `{"code": 0, "message": "ok", "data": {"service": "junqin_service"}}`。
  - 全部接口挂载于 `/api/junqin/*` 并统一返回 `{"code": 0, "message": "ok", "data": ...}`；统一异常映射：`4001` 参数/业务校验错误、`4003` 鉴权失败/权限不足/审计驳回、`5000` 内部或降级异常。
  - **跨组调用开关 `MOCK_BASE_SERVICES`**：
    - `false`（联调模式）：写前审计调 `POST http://127.0.0.1:8005/api/junjie/audit/check`，通知发送调 `POST http://127.0.0.1:8004/api/wenhao/notify/send`（不越权直写 `ai_audit_log` / `notification_log` / `todo_item`）。
    - `true`（单兵演示模式）：打印 `[MOCK]` 日志，执行本地规则审计（可选 `AUDIT_MOCK_USE_DIFY`）并写入 `ai_audit_log`；通知写 `notification_log` 并桥接 `M0-05` 微信/短信通道；定时扫库幂等写/更新 `todo_item`。

### 4.4 统一身份上下文、Dify 多意图/循环优化与前端显隐（全队复用升级）
1. **统一身份与上下文接口（`POST /api/junqin/auth/verify-context` + `backend/shared/auth_client.py`）**：
   - 输入：`session_token`（或 Header `X-Session-Token`）、`required_permission`（可选动作码）、`include_profile`（默认 `true`）。
   - 输出三段脱敏结构（`{code: 0, message: "ok", data: ...}`）：
     - `identity`：`valid`、`authorized`、`user_id`、`student_id`、`real_name`、`role_code`、`user_type`、`department`、掩码 `phone`；
     - `basic_profile`：学生含 `student_no`、`school`、`major`、`grade`、`abroad_country`、`class_teacher_name`；员工含 `department`、`user_type`；
     - `profile_summary`（按需开关，严格遵守双不可见）：学生仅返回 `application_progress` 当前阶段与近期 `academic_deadline` 统计，**绝不查询或暴露 `student_psych_alert`、`student_psych_profile` 或销售侧 `customer_profile` 评分**；员工返回安全部门角色摘要。
   - 同时下发 `visible_modules`（后端驱动的侧边栏与模块列表）、`visible_menus`（兼容旧字段）、`capabilities`（动作级权限列表，如 `leave.approve`、`score.edit`）及 `demo_enabled`。
   - **全队复用底座**：`backend/shared/auth_client.py` 提供 `verify_context` 与 FastAPI 依赖 `require_context`，支持 `MOCK_BASE_SERVICES=true` 降级；`dify/junqin/M0-05_auth_verify_tool.yml` 可直接发布为全队复用的 Dify 鉴权工具 `junqin_auth_verify`。
2. **Dify 单意图 / 多意图队列 / 槽位循环熔断优化（`dify/junqin/`）**：
   - **规则快通道前置**：在调 LLM 前先用 Code 节点匹配确定性输入（`确认`、`取消`、`继续` 及高频查询指令），零延迟命中并省 Token。
   - **权限裁剪意图与置信度门槛**：从 `permissions_json` 动态拼装当前用户允许的动作清单注入 LLM 提示词，隐藏无权意图；要求 LLM 输出 `confidence (0~1)`，写操作低于 `0.75` 时先澄清不触发预览/落库。
   - **结构化副意图队列（`intent_queue`）**：将同轮中次要合法意图写入会话变量 `intent_queue`，主意图执行后提示用户“回复「继续」即可办理下一项”。
   - **槽位状态机（`active_slot`）+ 3 轮熔断**：增量追踪 `{"action", "filled", "missing", "rounds"}`；取消或切换话题自动清空；连续追问满 `3` 轮仍缺必填参数时自动熔断并下发对应 H5 表单直达链接（`/wechat_app/h5/?view=...`）。
3. **后端驱动的前端显隐（“用户察觉不到功能缺失”）**：
   - 侧边栏、`更多模块`（`M1`–`M5` 占位）及页面内操作按钮全部按后端下发的 `visible_modules` 与 `capabilities` 渲染；无权条目不入 DOM（不置灰、不弹 403），越权路由静默重定向回当前身份默认首页；演示切换条严格受 `demo_enabled` 控制。

### 4.5 核心业务与技术边界注解
1. **Dify 与 FastAPI 职责划分**：总体采取“Dify 为主、FastAPI 为辅”，但绝不为了用 Dify 而做多次迂回调用；对 Python 更擅长的局部逻辑（库表读写、鉴权与行级范围检查、审批状态机、定时扫库、重试与对账等）由 FastAPI 主导实现，Dify 负责意图路由、状态会话与摘要节点。
2. **仓库 DSL 占位与远程 Dify 实测演进**：仓库内 5 份 `.yml` DSL 保持通用占位与空模型配置并通过离线结构校验，后端同时保留完整本地降级能力以保证无大模型环境不阻塞；在此基础上，团队远程 Dify 服务器（`http://192.168.2.137`）已完成 5 应用导入、8 标签归类、`deepseek-v4-flash` 绑定与网关 `GATEWAY_HOST` 回调全链路验收。
3. **投诉表单直调与审计 Mock 切换**：Web/H5 表单提交投诉由 FastAPI 直调本地无状态摘要流程 `M4-03_complaint_summary_workflow.yml`；写前审计在本地 Mock 模式下默认使用确定性规则引擎，并提供 `AUDIT_MOCK_USE_DIFY` 可选 Dify 副模型审核开关。
4. **微信端选型 C（测试一致性优先）**：不申请也不使用真实上线公众号与小程序，以公众号模拟为主 + 兼容美观的移动 H5 为辅，保留日后直接切换微信公众平台测试号（`WECHAT_SANDBOX`）的一致性。
5. **M3-08 请假双入口闭环**：老师/班主任审批请假支持“助手对话审批（含二次确认）+ 网页表单审批”双入口，审批流完全在自建系统内部闭环。
6. **定时扫库与 `todo_item` 联动**：回调通知直调文浩 `M0-08`；“请假超时提醒 / 投诉待跟进催办”由俊钦定时扫库触发，通知同时顺带幂等维护 `todo_item`（`MOCK_BASE_SERVICES=true` 时本地写库，`false` 时不越权直写）。
7. **M0-05 移动微信/企微自建应用（Bot 2.0）与交互式故障对账**：原基线以无企微环境下的移动微信模拟器与兼容网页实现；在此基础上现已补充打通个人免费未认证企业微信自建应用 + 腾讯云 CVM 固定公网出口 Nginx 反代，支持真手机企微及个人微信插件双向收发 Dify 对话与 H5 卡片，并升级为双端兼容「镁学助手 2.0」：中性 3×5 底部 `click` 菜单 + 后端按角色/权限裁剪下发、聊天自助绑定与 120 秒单次免密 H5 票据、独立 JSON + 外部/Dify HTTP 令牌热改各角色预设问题、按角色/个体多流程路由表预留队友入口、企微原生/H5 多格式文件收发落盘。外部系统仍支持本地模拟并在 Demo 内置可交互故障注入开关（手动触发超时/失败 → 3 次退避重试 → 对账补偿看板）。
8. **前端现阶段定位**：当前仅作接口对接与权限显隐的轻量适配，不做复杂视觉重构；后期会另行重新设计一版全站风格统一的 UI。

---

## 五、质量把关、审查与推送节奏

1. **Git 基线与隔离初始化**：完成 `origin/dev` 对齐、可复用底座推入 `dev`、清理 `origin/feat` 后切出规范分支 `feat/junqin`（保留 `junqin` 作备份）与环境隔离。
2. **工程落地与自测**：完成数据库重建、网关、业务后端、轻量前端适配、Dify 5 份 DSL、企微 CVM 与 Bot 2.0 升级、团队增量 SQL/使用说明，自测通过 `ruff`、`pytest`（125 passed）、双端口实机冒烟、远程 Dify 真联调、真手机企微插件实测及 Playwright 界面校验。
3. **独立审计与 Review**：核查工作区隔离、`TEAM_DEV_GUIDE.md` 契约合规性、无过度防御性代码、无密钥泄露。
4. **提交与推送**：以 `<type>(junqin): <描述>` 规范提交到 `feat/junqin`，并推送 `git push origin feat/junqin`。

---

## 六、任务认领与团队进度同步（截至 2026-12-18）

### 6.1 俊钦个人认领任务进度表
| 任务卡 / 模块 | 核心交付物 | 当前状态 | 待收尾 / 联调事项 |
| :--- | :--- | :--- | :--- |
| **全队复用底座** | `backend/gateway/`（8000，含 `GATEWAY_HOST`）、`backend/shared/auth_client.py`、`verify-context`、`M0-05_auth_verify_tool.yml` | **已完成并合入 `origin/dev`** (`ef90f96` / `1af36d6`) | 待队友服务启动后接入调用与端到端校验 |
| **M0-05 系统集成适配层** | 5 通道连接器、微信模拟器与 H5（`frontend/wechat_app/`）、未认证企微自建应用+CVM 反代、可交互故障注入与 3 次重试对账、`MOCK_BASE_SERVICES` | **已完成闭环并打通真手机企微** (`5fb287e`) | 待选配 `WECHAT_SANDBOX` 测试号及关闭 Mock 真联调 |
| **M3-08 学生业务综管** | 成绩录入/查询/二次确认修改（含写前审计）、请假双入口审批、投诉跟进 | **已完成闭环** (`925784a`) | 待联调俊杰真实审计 `8005` |
| **M4-01 请假申请与审批闭环** | 请假/审批/查询/撤销/销假、定时扫库超时提醒与 `todo_item` 联动 | **已完成闭环** (`925784a`) | 待联调文浩真实通知中心 `8004` |
| **M4-03 售后反馈与投诉工单** | 提交/直调 Dify 无状态摘要 4 分类/补充材料/结案评价/超期催办升级 | **已完成闭环并跑通远端 Dify** (`3a5a3c7`) | `192.168.2.137` 已绑定 `deepseek-v4-flash`，`summary_source=dify` 实测通过 |
| **EX-02 读库数据清洗脱敏** | 统一 Repository/Schema 读库清洗与手机号/邮箱掩码、双不可见隔离 | **已完成** (`3a5a3c7`) | 已覆盖单测与接口实机检验 |
| **Web 工作台与微信前端** | `frontend/junqin_web/`、`frontend/wechat_app/`（轻量适配与后端驱动权限隐藏） | **本阶段完成** (`3a5a3c7`) | 后期将统一重新设计一版全站风格一致的 UI |
| **远程 Dify 5 应用集成** | `http://192.168.2.137` 导入 5 应用、8 标签归类、3 工具发布、主路由绑定与 `GATEWAY_HOST` 回调配置 | **已完成并全链路验收通过** | 4 大场景均命中 `source="dify"`（22 次真实回调全 200），Web/公众号/H5 浏览器实机走查 0 报错；`GATEWAY_HOST` 已同步至 `origin/dev`（`1af36d6`） |
| **企微自建应用与 Bot 2.0** | `wecom` 适配器/路由/门户/媒体、`config/wecom_portal.json`、`scripts/{setup_cvm_wecom_proxy.sh,start_local_tunnel.ps1,sync_wecom_menu.py}`、H5 免密票据与 `?view=upload` | **真手机基础链路已打通；Bot 2.0 本地闭环 125 项测试通过** | 中性 3×5 菜单、预设热更新 API、多流程路由、120s 免密 H5 与多格式文件上传已完成本地及 Playwright 验证；待在 CVM 同步线上菜单并真机复验新版菜单/文件链路 |
| **团队 SQL 与使用说明交付** | `sql/junqin_ddl.sql`、`sql/junqin_seed.sql` 及 `docs/模块功能使用说明/` 下 5 份 `*_使用说明.md` | **已完成并实库/源码核验通过** | 严格遵守只增不改删（含两张集成表 `ON UPDATE` 时间戳自动刷新）与 0–9 章节规范；临时库 39 表及种子幂等验证通过 |

### 6.2 团队 6 人远端进度对齐（基于 `origin/*` 分支实况）
| 成员 | 远端分支 | 最新提交 | 当前客观进展 | 与俊钦联调依赖 |
| :--- | :--- | :--- | :--- | :--- |
| **俊钦 (`junqin`)** | `origin/dev` / `origin/feat/junqin` | `1af36d6` / `feat/junqin` | 底座与 `GATEWAY_HOST` 已合入 `dev`，个人模块、远程 Dify、真机企微、增量 SQL 与 5 份使用说明全部就绪 | 输出网关与统一鉴权上下文底座 |
| **杨泽楠 (`zenan`)** | `origin/feat/zenan`（已合入 `origin/dev`） | `71d0761` | 已合入部分核心模块并持续推进 `M1-03` 规则引擎与 API | 前端 `M1`/`M3` 占位后续接 `8002` |
| **吕庆 (`lvqing`)** | `origin/feat/lvqing` | `1c3093f` | 已合入客服相关服务并完成 MySQL 通道验证 | 后续联调模型降级（`8003`）与客服入口 |
| **文浩 (`wenhao`)** | `origin/feat/wenhao` | `183b14f` | 已迁移至 `feat/wenhao` 并同步 `dev` 指南，业务服务待合入 | **核心依赖**：通知中心 `M0-08`（`8004`），当前走 Mock |
| **俊杰 (`junjie`)** | `origin/feat/junjie` | `bbaf217` | 已迁移至 `feat/junjie` 并对齐 Dify EX-01 契约 | **核心依赖**：写前审计 `M0-04`（`8005`），当前走 Mock |
| **齐镁 (`qimei`)** | `origin/feat/qimei` | `3a43f9b` | 已持续提交申请中心、AI 文书、全生命周期等模块 | 共用学生域只读联动与 `8006` 网关预留 |

### 6.3 后续关键里程碑
1. 远程 Dify（5 份应用）与未认证企微自建应用+CVM 双向通道均已实机打通；增量 SQL（`sql/junqin_ddl.sql` / `sql/junqin_seed.sql`）与 5 份使用说明文档已交付归档。
2. 文浩（`8004`）与俊杰（`8005`）服务就绪后，将 `MOCK_BASE_SERVICES` 切换为 `false` 开展跨组真联调。
3. 阶段后期统一重新设计并升级一版全站风格一致的前端 UI。
4. 按演示需要可选配 `WECHAT_MODE=WECHAT_SANDBOX` 接入微信公众平台测试号。
