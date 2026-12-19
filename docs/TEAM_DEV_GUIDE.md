# 留学服务机构 AI 系统 — 团队协作与 AI 开发指导总文档

> **文档定位**：本文档是本项目的**唯一开发与协作总纲**，同时面向**全体团队成员**与**各位成员使用的 AI 编程助手**。
> **依据来源**：《客户需求表.xlsx》、三次项目会议纪要（12/15、12/16 上午、12/16 下午）、《功能任务卡 · 认领板.html》以及《db_init.sql》。

---

## 一、项目全景与核心设计原则

为留学服务机构（粤教服务）打造一套覆盖三类人群的 AI 系统：
1. **对外客服 Agent（官网 / 公众号）**：面向潜在客户，**打开即用、无需登录**（保留弱化注册/登录入口用于沉淀联系方式与咨询记录），覆盖公司/业务/政策问答、课程推荐、活动报名、FAQ 秒回与日常闲聊。
2. **企业智能助手（内部管理系统 / 企微 / 小程序）**：面向员工（销售顾问、班主任/老师、管理层），服务核心是**让员工更好地服务客户**，覆盖客户研判、意向客户池、口述日报、组织架构/新人指引、学生业务综管与主动待办推送。
3. **学生智能助手（学生端 Web / 微信小程序）**：面向已报名学生，覆盖请假与考务、心理关怀与高危预警（退费/退单/自伤/家庭变故）、售后投诉工单、进度追踪、海外生活支持与增值升学转化。
4. **智能报告（派生汇总层）**：统一界面按权限控制可见内容（管理员看全部、老师看部分）。

### 会议拍板的 6 条架构红线（不可违背）
1. **权限模型 = “隐藏接口”而非“拒绝访问”**：后端统一下发 `visible_modules` 与 `capabilities`，前端按权限动态渲染可用模块与操作按钮，不渲染无权条目、不提示“无权访问”，越权路由静默回落，让用户感知不到缺失。
2. **官网 vs 内部系统隔离**：官网（潜在客户/学生入口）与内部员工管理系统分开路由/独立部署（可通过网关/反代按路径或域名分发），老师不从官网进入。
3. **画像“双不可见”与两套存储**：用户画像对客户不可见（可放演示性五维图）、对销售也不可见原始打分（仅推送结论性文字与匹配度）；潜在客户画像与正式客户画像分表存储。
4. **写库前必过审计 LLM**：所有 AI 自动写库操作必须经过**独立审计模型（与主模型不同）**校验通过后再落库，并记录 `ai_audit_log`。
5. **严谨操作不塞进模糊意图**：成绩录入、请假审批、投诉处理等严谨操作通过提醒链接跳转专门界面或精确表单处理，不做模糊聊天猜测。
6. **数据库不做物理外键**：所有表关联在应用层维护，禁止在 MySQL 中创建 `FOREIGN KEY` 约束。

---

## 二、团队分工与工作区严格隔离

### 2.1 成员标识与目录/端口/分支映射表

| 成员 | 英文标识 (`<name>`) | FastAPI 服务目录 | 本地端口 | Web 前端目录 | Dify 工作流目录 | Git 分支 | 认领任务卡 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **俊钦** | `junqin` | `backend/junqin_service/` | `8001` | `frontend/junqin_web/` + `frontend/wechat_app/` | `dify/junqin/` | `feat/junqin` | M0-05 集成适配层(网关/微信)、M3-08 学生综管、M4-01 请假审批、M4-03 售后工单 |
| **杨泽楠** | `zenan` | `backend/zenan_service/` | `8002` | `frontend/zenan_web/` | `dify/zenan/` | `feat/zenan` | M1-01~10 客户研判全套、M3-01~03/M3-12 意向客户与写安全、EX-01 |
| **吕庆** | `lvqing` | `backend/lvqing_service/` | `8003` | `frontend/lvqing_web/` | `dify/lvqing/` | `feat/lvqing` | M0-06 模型接入、M0-10 监控降级、M2-01/03/04/05/06/09/10/11/14 客服核心、M2-13(合) |
| **文浩** | `wenhao` | `backend/wenhao_service/` | `8004` | `frontend/wenhao_web/` | `dify/wenhao/` | `feat/wenhao` | M0-08 通知中心、M2-02/07/08/12 FAQ/RAG/秒回/质检、M2-13(合)、M3-10 主动待办推送 |
| **俊杰** | `junjie` | `backend/junjie_service/` | `8005` | `frontend/junjie_web/` | `dify/junjie/` | `feat/junjie` | M0-04 审计与 AI 日志、M3-04~07 日报/组织架构/入职指引、M5-01~08 智能报告全套 |
| **齐镁** | `qimei` | `backend/qimei_service/` | `8006` | `frontend/qimei_web/` | `dify/qimei/` | `feat/qimei` | M4-02/04~10 心理关怀/学业考务/进度追踪/生活支持/增值转化/数据隔离/通知/高危预警 |

> **公共底座说明**：
> - `M0-01`（统一知识库目录）、`M0-02`（统一主数据模型 `db_init.sql`）、`M0-03`（基础账号角色鉴权）作为公共底座放在 `dify/knowledge/`、`docs/` 和 `backend/shared/`，由组长/底座脚本初始化，**任何个人不得私自修改**；如需新增公共字段或公共工具，须在群内同步后由负责人合并。
> - `M0-07`（运营后台）与 `M0-09`（评测闭环）暂列为后期拓展项。
> - `M3-09`（NL2SQL）、`M3-11`（指令式处理）、`EX-02` 随各自认领场景归属对应成员实现。

### 2.2 仓库目录结构

```text
EducationService/
├── AGENTS.md                   # AI 助手自动加载的全局规范（禁止私改）
├── .gitignore                  # 统一忽略规则（.env, __pycache__, node_modules 等）
├── .agent/                     # 共享 Agent 规则或本地工作流配置
├── backend/
│   ├── shared/                 # 公共底座：MySQL连接池、统一响应体、JWT鉴权、脱敏工具
│   ├── gateway/                # 统一网关 (Port 8000, junqin 维护)：路由转发与跨域处理
│   ├── junqin_service/         # Port 8001 (junqin 独占)
│   ├── zenan_service/          # Port 8002 (zenan 独占)
│   ├── lvqing_service/         # Port 8003 (lvqing 独占)
│   ├── wenhao_service/         # Port 8004 (wenhao 独占)
│   ├── junjie_service/         # Port 8005 (junjie 独占)
│   └── qimei_service/          # Port 8006 (qimei 独占)
├── dify/
│   ├── knowledge/              # 公共知识库原始文档与切片目录（Dify 统一挂载）
│   ├── junqin/                 # junqin 的 Dify DSL/Workflow 导出文件
│   ├── zenan/                  # zenan 的 Dify DSL/Workflow 导出文件
│   ├── lvqing/                 # lvqing 的 Dify DSL/Workflow 导出文件
│   ├── wenhao/                 # wenhao 的 Dify DSL/Workflow 导出文件
│   ├── junjie/                 # junjie 的 Dify DSL/Workflow 导出文件
│   └── qimei/                  # qimei 的 Dify DSL/Workflow 导出文件
├── frontend/
│   ├── junqin_web/             # 集成门户壳 / 学生综管 / 请假与工单 Web 界面
│   ├── wechat_app/             # 微信小程序 + 公众号 H5 适配端（junqin 主导，wenhao/lvqing 接入客服渠道）
│   ├── zenan_web/              # 客户研判台 + CRM 意向客户池 Web 界面
│   ├── lvqing_web/             # 官网客服 Agent 交互界面 + 活动报名页
│   ├── wenhao_web/             # FAQ 管理 / 会话质检 / 通知中心看板
│   ├── junjie_web/             # 日报工作台 + 智能报告可视化看板 + 审计日志台
│   └── qimei_web/              # 学生助手 Web 端（心理/考务/进度/海外生活）
└── docs/
    ├── TEAM_DEV_GUIDE.md       # 本文档
    ├── db_init.sql             # MySQL 8.0 建表脚本（35张表，无外键）
    ├── db_seed.sql             # 测试种子数据
    └── ...                     # 甲方资料、会议纪要、认领板
```

---

## 三、统一命名规范

| 对象类型 | 命名风格 | 格式示例 | 说明 |
| :--- | :--- | :--- | :--- |
| **数据库表名** | `snake_case`（单数名词） | `customer_profile`, `student_psych_alert` | 按业务前缀分组：`sys_` / `crm_` / `student_` |
| **数据库字段** | `snake_case` | `create_time`, `update_time`, `user_id` | 公共时间字段统一用 `create_time` / `update_time` |
| **数据库索引** | `pk_` / `uk_` / `idx_` / `ft_` | `uk_username`, `idx_student_id` | 主键统一 `id BIGINT UNSIGNED AUTO_INCREMENT` |
| **Python 模块/文件** | `snake_case.py` | `lead_router.py`, `audit_client.py` | 路由文件建议按 `*_router.py`、服务 `*_service.py` |
| **Python 类 / Schema** | `PascalCase` | `LeadCreateRequest`, `AuditResult` | 请求/响应 Schema 后缀 `Request` / `Response` |
| **FastAPI 路由前缀** | `/api/<name>/<resource>` | `/api/zenan/leads`, `/api/junqin/leaves` | 网关 `8000` 统一按 `<name>` 转发到对应端口 |
| **Dify 工作流文件** | `<card_id>_<slug>.yml` | `M1-03_rule_engine.yml`, `M2-04_intent_router.yml` | 导出 DSL 存入 `dify/<name>/` 以便版本管理 |
| **Git 分支名** | `<type>/<name>` | `feat/junqin`, `fix/wenhao-notify` | 个人开发固定使用 `feat/<name>` |

---

## 四、统一功能开发架构

### 4.1 后端微服务与网关聚合架构

```text
  [Web 端 / 微信小程序 / 公众号]
                 │
                 ▼
    [统一网关 backend/gateway (Port 8000)]  ──▶ 统一鉴权(JWT/OpenID) + 路由分发
                 │
    ┌────────────┼────────────┬────────────┬────────────┬────────────┐
    ▼            ▼            ▼            ▼            ▼            ▼
junqin:8001  zenan:8002  lvqing:8003  wenhao:8004  junjie:8005  qimei:8006
    │            │            │            │            │            │
    └────────────┴────────────┴─────┬──────┴────────────┴────────────┘
                                    │
                   ┌────────────────┴────────────────┐
                   ▼                                 ▼
         [Dify 工作流黑盒接口]              [MySQL 8.0 (education_service)]
```

1. **统一返回格式（所有服务必须遵守）**：
   ```json
   {
     "code": 0,
     "message": "ok",
     "data": {}
   }
   ```
   - `code = 0` 表示成功；`4001` 参数校验失败；`4003` 审计模型驳回；`5000` 服务内部/模型降级异常。
2. **标准 FastAPI 目录模板（每人 `backend/<name>_service/` 内部结构一致）**：
   ```text
   backend/<name>_service/
   ├── main.py          # FastAPI 实例、注册路由、健康检查 GET /health
   ├── config.py        # 读取环境变量（DB_URL, DIFY_API_KEY, SERVICE_PORT）
   ├── routers/         # 路由层（只做参数校验与调用 service）
   ├── services/        # 业务逻辑层（含调用 Dify API 与审计客户端）
   ├── schemas/         # Pydantic 请求/响应模型
   └── requirements.txt # 个人额外依赖
   ```
3. **公共基类接口契约与 Mock 降级要求（由对应组员自行编码实现，严禁跨库直接写他人表）**：

   > **并行开发铁律（Mock 降级）**：各业务方在调用下方跨组基类接口时，**必须在各自的客户端调用代码中实现 `MOCK_BASE_SERVICES=true` 降级分支**——当对方服务尚未启动或连接超时时，自动返回下方约定的 Mock JSON 并打印 `[MOCK]` 日志，确保单模块独立开发时不互相阻塞。

   - **统一身份与上下文校验（负责人：`junqin:8001`，调用方：全员）**：
     - 接口：`POST /api/junqin/auth/verify-context`（公共 Python 客户端见 `backend/shared/auth_client.py`，可复用 Dify 工具见 `dify/junqin/M0-05_auth_verify_tool.yml`）
     - 请求体：`{"session_token": "...", "required_permission": "leave.approve", "include_profile": true}`
     - 响应体（及 Mock 默认值）：`{"code": 0, "message": "ok", "data": {"valid": true, "authorized": true, "identity": {"user_id": 5, "student_id": 1, "real_name": "张明宇", "role_code": "student"}, "basic_profile": {"student_no": "SG2026001", "abroad_country": "新加坡"}, "profile_summary": {}, "visible_modules": ["leave", "feedback", "scores", "chat", "M4"], "capabilities": ["leave.create", "leave.view"]}}`
     - 实现要求：`junqin` 维护身份、脱敏基础档案与安全摘要（严格隔离心理预警与客户评分，遵循双不可见）；队友通过 `backend/shared/auth_client.py` 的 `verify_context`/`require_context` 或 Dify `junqin_auth_verify` 工具复用，支持 `MOCK_BASE_SERVICES=true` 降级并在各自 FastAPI 服务端二次执行行级范围校验。
   - **审计 LLM 与 AI 日志（负责人：`junjie:8005`，调用方：`zenan` / `junqin` / `qimei` / `lvqing`）**：
     - 接口：`POST /api/junjie/audit/check`
     - 请求体：`{"module_name": "M1_profile", "operator_id": 4, "action_type": "db_write", "target_table": "customer_profile", "primary_model": "qwen-plus", "payload": {...}}`
     - 响应体（及 Mock 默认值）：`{"code": 0, "message": "ok", "data": {"audit_status": "approved", "audit_model": "deepseek-v3", "audit_reason": "校验通过", "audit_log_id": 1}}`
     - 实现要求：`junjie` 负责实现独立审计模型校验与 `ai_audit_log` 落库；各调用方负责在写库前调用并在未联调时走 Mock 降级。
   - **模型接入与降级（负责人：`lvqing:8003`，调用方：全员可选）**：
     - 接口：`POST /api/lvqing/llm/invoke`
     - 请求体：`{"scene": "customer_service", "prompt": "...", "messages": [...], "allow_fallback": true}`
     - 响应体（及 Mock 默认值）：`{"code": 0, "message": "ok", "data": {"reply": "...", "model_used": "qwen-plus", "is_fallback": false}}`
     - 实现要求：`lvqing` 负责按 `llm_model_config` 优先级实现主模型失败自动切换及最终固定套话兜底；调用方支持 `MOCK_BASE_SERVICES` 降级。
   - **通知中心（负责人：`wenhao:8004`，调用方：`junqin` / `qimei` / `junjie`）**：
     - 接口：`POST /api/wenhao/notify/send`
     - 请求体：`{"user_id": 3, "notification_type": "psych_alert", "title": "...", "content": "...", "target_url": "/student-manage/alerts/1", "channels": ["system", "wechat"], "related_type": "student_psych_alert", "related_id": 1}`
     - 响应体（及 Mock 默认值）：`{"code": 0, "message": "ok", "data": {"send_status": "sent", "retry_count": 0, "log_id": 1}}`
     - 实现要求：定时与触发条件由各业务方自管；`wenhao` 负责实现免打扰、频率限制、失败重试（上限 3 次）与写入 `notification_log`；各调用方在未联调时走 Mock 降级。

4. **Dify 共享实例与密钥安全规范**：
   - **统一实例**：全队共用同一个 Dify 实例（或共享团队 Workspace），每人建独立 App（对应自己认领卡），并将导出后的工作流 DSL（`<card_id>_<slug>.yml`）放入 `dify/<name>/`。
   - **公共知识库**：原始文档与切片统一存放在 `dify/knowledge/` 并同步至 Dify 共享知识库目录，禁止私自删除他人切片。
   - **密钥隔离**：所有数据库密码、Dify App Key、大模型 API Key 统一配置在本地根目录 `.env`（参考 [.env.example](../.env.example)），**严禁写入代码或提交到 Git**。

---

## 五、数据库表设计规范与成员分配（共 35 张表）

### 5.1 表设计统一风格
- **引擎与字符集**：`InnoDB`，`utf8mb4` / `utf8mb4_unicode_ci`。
- **无物理外键**：全部关联字段（如 `student_id`、`user_id`）仅建普通索引 `KEY idx_*`，不在表结构中写 `FOREIGN KEY`。
- **标准公共字段**：每张表必须包含 `id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY`、`create_time DATETIME DEFAULT CURRENT_TIMESTAMP`；有更新语义的表必须包含 `update_time DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP`。
- **完整 DDL 与测试数据**：见 [db_init.sql](db_init.sql)（35张表）与 [db_seed.sql](db_seed.sql)。

### 5.2 表关系全景（逻辑关联，无物理外键）

```text
[基础底座] sys_role ◀── sys_user ──▶ sys_organization
                           │
        ┌──────────────────┼──────────────────┐
        ▼                  ▼                  ▼
  [客户研判 & CRM]     [客服 Agent]        [学生业务]
  customer_source     chat_session        student_info
        │                  │                  ├── student_score
        ▼                  ▼                  ├── student_admin_service ──▶ academic_deadline
  customer_profile    chat_message            ├── student_psych_profile / record / alert
        ▲                  │                  ├── student_feedback_ticket
        │                  ▼                  └── application_progress
  potential_customer_profile (双表联立)
        │
        ▼
    crm_lead ──▶ crm_follow_up
        │
  [员工与报告] employee_daily_report / todo_item / report_generation / notification_log / ai_audit_log
```

### 5.3 35 张表的成员分配（Owner 写权限 vs Reader 只读权限）

> **隔离规则**：只有 **Owner** 可以在自己的 FastAPI 服务中对该表执行 `INSERT / UPDATE / DELETE`；其他成员若需读取，仅可执行 `SELECT` 或调用 Owner 提供的 API。

| 所属域 | 表名 | 中文名称 | Owner (写权限) | Readers (只读/调用) | 核心功能与关键字段说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **基础底座** | `sys_role` | 系统角色字典表 | 公共底座 (`junqin` 维护) | 全员 | `role_code`, `role_name`, `status`（admin/employee/manager/team_leader/student） |
| **基础底座** | `sys_user` | 统一用户表 | 公共底座 (`junqin` 维护) | 全员 | `username`, `user_type`, `role_id`, `wechat_openid`, `wecom_userid`, `status` |
| **基础底座** | `sys_organization` | 组织架构表 | `junjie` (M3-06) | 全员 | `org_name`, `parent_id`, `org_level`, `manager_id`, `sort_order` |
| **基础底座** | `ai_audit_log` | 操作审计与 AI 日志表 | `junjie` (M0-04) | 全员 (写入须调审计接口) | `module_name`, `action_type`, `target_table`, `primary_model`, `audit_model`, `audit_status`, `manual_override` |
| **基础底座** | `llm_model_config` | 大模型接入与降级配置表 | `lvqing` (M0-06/10) | 全员 | `model_code`, `provider`, `role_type`(primary/fallback/audit), `priority`, `fail_count`, `status` |
| **基础底座** | `notification_log` | 提醒通知记录表 | `wenhao` (M0-08/M3-10) | 全员 (通过通知接口触发) | `user_id`, `notification_type`, `target_url`, `channel`, `status`, `retry_count`, `send_time` |
| **客户研判** | `profile_rule` | 用户画像研判规则表 | `zenan` (M1-03) | `lvqing`, `junjie` | `product_line`(新加坡/中德), `rule_name`, `rule_content`(JSON), `match_prompt`, `priority` |
| **客户研判** | `customer_source` | 客户信息来源记录表 | `zenan` (M1-01/02) | `junjie` | `source_type`(text/pdf_resume/excel), `raw_content`, `file_url`, `parse_status`, `parse_result` |
| **客户研判** | `customer_profile` | 正式客户画像研判结果表 | `zenan` (M1-03~07) | `junjie` (M5-01) | `customer_name`, `contact_info`, `rule_id`, `match_result`, `matched_product`, `match_score`, `profile_stage`, `confidence_score`, `is_reviewed` |
| **客户研判** | `potential_customer_profile` | 潜在客户画像表 | `zenan` (M1/EX-01) | `lvqing`, `junjie` | `visitor_session_id`, `contact_info`, `dimension_scores`(JSON), `composite_score`, `threshold_level`, `has_competitor_flag`, `formal_profile_id` |
| **CRM 线索** | `crm_lead` | 意向客户表 | `zenan` (M3-01~03) | `junjie` (M5-01), `qimei` | `customer_name`, `contact_info`, `intended_country`, `customer_profile_id`, `status`(new/contacting/qualified/signed/lost), `owner_employee_id` |
| **CRM 线索** | `crm_follow_up` | 客户跟进记录表 | `zenan` (M3-02/03) | `junjie` (M5-01) | `lead_id`, `employee_id`, `follow_type`, `content`, `next_plan` |
| **客服 Agent** | `knowledge_base` | 核心文档知识库表 | `lvqing` (M2-01) | `wenhao` (M2-07 RAG) | `category`(company_info/business/policy/faq/overseas_life), `title`, `content`, `source_file`, `chunk_index` |
| **客服 Agent** | `faq_item` | FAQ 高频问答库表 | `wenhao` (M2-02/08) | `lvqing`, `junjie` (趋势报告) | `category`, `question`, `keywords`(JSON), `answer`, `source_type`(manual/ai_collected), `confidence`, `hit_count` |
| **客服 Agent** | `chat_session` | 客服会话表 | `wenhao` (M2-12) | `lvqing`, `zenan` | `session_id`, `user_id`, `visitor_name`, `visitor_contact`, `status`, `last_message_time` |
| **客服 Agent** | `chat_message` | 客服消息记录表 | `wenhao` (M2-12) | `lvqing`, `junjie` | `session_id`, `role`, `content`, `intent_code`, `tokens_used`, `response_time_ms` |
| **客服 Agent** | `intent_config` | AI 意图识别配置表 | `lvqing` (M2-04) | `wenhao`, `qimei`, `junqin` | `intent_code`, `intent_name`, `scene`(customer_service/enterprise/student), `system_prompt`, `routing_rule` |
| **客服 Agent** | `course_project` | 课程与项目表 | `lvqing` (M2-03/06) | `zenan`, `qimei` (M4-07 增值) | `project_name`, `category`, `target_audience`, `price`, `duration`, `tags`(JSON) |
| **客服 Agent** | `event_lecture` | 活动与讲座表 | `lvqing` (M2-03/09) | `wenhao` | `event_name`, `event_type`, `start_time`, `location`, `max_participants`, `current_participants` |
| **客服 Agent** | `event_registration` | 活动报名表 | `lvqing` (M2-09) | `zenan` (线索沉淀), `junjie` | `event_id`, `user_id`, `customer_name`, `contact_info`, `status` |
| **学生业务** | `student_info` | 学生信息扩展表 | `qimei` (M4-08) | `junqin` (M3-08), `junjie` | `user_id`, `student_no`, `school`, `major`, `abroad_country`, `class_teacher_id`, `status` |
| **学生业务** | `student_score` | 学生成绩表 | `junqin` (M3-08) | `qimei` (M4-04) | `student_id`, `course_name`, `score`, `semester`, `credit`, `recorded_by` |
| **学生业务** | `student_admin_service` | 学生行政服务表（请假/考务） | `junqin` (M3-08/M4-01) | `qimei`, `wenhao` | `student_id`, `service_type`, `leave_type`, `start_time`, `end_time`, `status`, `approver_id`, `related_academic_id` |
| **学生业务** | `academic_deadline` | 学业关键节点/DDL 表 | `qimei` (M4-04) | `junqin`, `wenhao` | `student_id`, `deadline_type`, `title`, `deadline`, `reminder_enabled`, `reminder_days`, `status` |
| **学生业务** | `student_psych_profile` | 心理健康画像表 | `qimei` (M4-02) | `junjie` (M5-04) | `student_id`, `latest_emotion_tag`, `emotion_score`, `risk_level`, `weekly_summary`(JSON) |
| **学生业务** | `student_psych_record` | 心理健康记录表 | `qimei` (M4-02) | `junjie` (M5-04) | `student_id`, `emotion_tag`, `emotion_score`, `interaction_content`, `trigger_keywords`(JSON), `record_date` |
| **学生业务** | `student_psych_alert` | 心理预警表 | `qimei` (M4-10) | `junqin`, `junjie` (M5-04), `wenhao` | `student_id`, `trigger_reason`, `risk_level`, `status`, `teacher_id`, `follow_record` |
| **学生业务** | `student_feedback_ticket` | 售后反馈工单表 | `junqin` (M3-08/M4-03) | `junjie` (M5-05), `qimei` | `student_id`, `ticket_type`, `category`, `title`, `content`, `status`, `priority`, `assignee_id`, `satisfaction`, `is_notified` |
| **学生业务** | `application_progress` | 留学申请进度追踪表 | `qimei` (M4-05) | `junqin`, `zenan` | `student_id`, `target_school`, `target_major`, `stage`, `deadline`, `next_action`, `handler_id` |
| **学生业务** | `overseas_life_knowledge` | 海外生活知识库表 | `qimei` (M4-06) | `lvqing` | `country`, `category`, `title`, `content` |
| **员工与报告** | `employee_daily_report` | 员工日报表 | `junjie` (M3-04/05) | `wenhao` | `employee_id`, `report_date`, `raw_content`, `content`, `key_progress`(JSON), `risks`(JSON), `status` |
| **员工与报告** | `onboarding_guide` | 新人入职指引知识库 | `junjie` (M3-07) | 全员 | `title`, `category`, `content`, `sort_order`, `status` |
| **员工与报告** | `todo_item` | 待办事项表 | `wenhao` (M3-10) | `junqin`, `qimei`, `junjie` | `assignee_id`, `todo_type`, `title`, `related_type`, `related_id`, `priority`, `status`, `due_time` |
| **员工与报告** | `report_generation` | 报告生成记录表 | `junjie` (M5-01~08) | 管理层前端 | `report_type`, `report_title`, `report_content`(JSON), `report_html`, `period_start`, `period_end`, `status` |
| **员工与报告** | `report_schedule` | 报告定时任务配置表 | `junjie` (M5-06) | `wenhao` | `report_type`, `schedule_cron`, `recipients`(JSON), `status`, `last_run_time` |

---

## 六、Git 协作与 Worktree 隔离管理

### 6.1 分支模型
- **`main`**：受保护主分支，仅用于稳定版本发布与最终答辩演示。
- **`dev`**：日常联调集成分支，所有人开发完成后提 PR 合并到 `dev`。
- **`feat/<name>`**：个人独占开发分支（`feat/junqin`、`feat/zenan`、`feat/lvqing`、`feat/wenhao`、`feat/junjie`、`feat/qimei`）。

### 6.2 标准初始化与 Worktree 操作命令

#### 场景 A：每位成员在自己电脑上开发（推荐标准 Git 分支）
```bash
git clone <远程仓库URL> EducationService
cd EducationService
git checkout -b feat/<你的拼音> origin/dev   # 若远端暂无，从 main/dev 切出
```

#### 场景 B：本地多任务 / 多 AI 会话并行（使用 `git worktree` 物理隔离工作区）
```bash
# 1. 初始化仓库（仅首次由组长执行一次）
git init -b main
git add .
git commit -m "chore: init project structure, AGENTS.md and db schema"
git branch dev

# 2. 为指定成员创建独立 worktree（位于仓库同级 ../worktrees/<name>，互不干扰）
git worktree add -b feat/junqin ../worktrees/junqin dev
git worktree add -b feat/zenan  ../worktrees/zenan  dev
git worktree add -b feat/lvqing ../worktrees/lvqing dev
git worktree add -b feat/wenhao ../worktrees/wenhao dev
git worktree add -b feat/junjie ../worktrees/junjie dev
git worktree add -b feat/qimei  ../worktrees/qimei  dev

# 3. 查看所有 worktree 状态
git worktree list
```

### 6.3 提交与合并纪律
1. **提交前自检路径**：`git status` 确认修改文件**全部位于自己名下目录**（`backend/<name>_service/`、`frontend/<name>_web/`、`dify/<name>/`）。
2. **个人 Agent 配置严禁入库**：[.gitignore](../.gitignore) 已屏蔽 `.env` 及各类个人 AI 工具目录（`.agent/*`、`.gemini/`、`.claude/`、`.cursor/`、`.windsurf/`、`*.local.md` 等），切勿强行 `git add -f`。
3. **Commit Message 规范**：`<type>(<name>): <简明描述>`，如 `feat(junqin): add leave approval api`。
4. **每日同步两次**：先 `git pull --rebase origin dev`（或 `git merge dev`）在本地解决冲突后，再发起 PR 合并到 `dev`。
5. **禁止直接修改他人目录与公共底座**：若确实需要调整 `backend/shared/` 或 `docs/db_init.sql`，先在团队群同步，由负责人单独提交至 `dev`。

---

## 七、防拷打检查清单（合并与答辩前必检）

1. **多意图拆分策略（`lvqing` 主导，含多意图模块通用）**：
   - 当用户一句话包含多个意图（如既问学费又要求报名活动）时，必须采用**“主意图立即执行 + 副意图结构化引导确认 / 队列依次接续”**的策略，严禁直接丢弃副意图或导致上下文串线。
2. **优惠释放与价格合规（`zenan` 争取客源模块红线）**：
   - “争取客源 / 多方对比”场景**禁止 AI 直接承诺底价或口头随意改价**，仅允许依据配置范围输出优惠券/早鸟权益建议并记录至跟进日志，由销售顾问最终拍板。
3. **数据脱敏与双不可见（全员接口必检）**：
   - 所有列表与对外接口返回的手机号、邮箱**必须掩码脱敏**（如 `138****0001`、`z***@example.com`）。
   - 遵循画像“双不可见”原则：前端严禁向潜在客户或普通销售直接展示客户画像原始权重评分与负向标签（可展示脱敏后的匹配度结论或演示性五维图）。

---

## 八、本地快速启动与联调自检清单

1. **一键拉起统一 MySQL 8.0 环境（推荐）**：
   ```bash
   cp .env.example .env
   docker compose up -d
   ```
   > 根目录 [docker-compose.yml](../docker-compose.yml) 会自动挂载并按顺序执行 `docs/db_init.sql` 与 `docs/db_seed.sql`（若需清空重建：`docker compose down -v && docker compose up -d`）。
   > 若使用本机已安装的 MySQL，请手动执行：`mysql -u root -p < docs/db_init.sql` 与 `mysql -u root -p < docs/db_seed.sql`。
2. **启动个人后端服务（以 `junqin` 为例）**：
   ```bash
   cd backend/junqin_service
   uvicorn main:app --reload --port 8001
   ```
3. **联调验收标准**：
   - `GET http://localhost:8001/health` 返回 `{"code": 0, "message": "ok", "data": {"service": "junqin_service"}}`。
   - 写库操作均已记录 `ai_audit_log`（单兵阶段 `MOCK_BASE_SERVICES=true` 时允许走约定 Mock）。
   - 前端页面通过网关 `http://localhost:8000/api/<name>/...` 调用无跨域报错。
