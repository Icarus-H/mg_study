# junjie_service · 组织与 M5 报告服务（M3-06 / M5-07 / M5-06 / M5-02 / M5-03 / M5-05 / M5-01 / M5-04 / M5-08）

纯 Python / FastAPI 模块。取数、指标和看板查询本身不接模型；M5-08 的 AI 解读是**用户点击后**才发起的可选上游调用，未配置时明确降级、不伪造摘要。当前服务版本 **0.5.0**，包含以下能力：

- **M3-06 组织架构查询**：只读部门、岗位和员工工作联系方式，供全员查询。
- **M5-07 智能报告数据底座**：以参数化只读 SQL 计算员工日报指标、校验数据、按同一口径钻取；唯一写操作是向 junjie 自己的 `report_generation` 表留痕 `sql_stats` 快照，不修改任何上游业务表。
- **M5-06 报告通用能力**：在 M5-07 指标/校验快照之上提供报告预览 → 确认归档的正式版本流程、重跑与版本历史、APScheduler 定时生成、PDF/Excel 导出、按角色的查看/导出权限，以及失败落库与通知（wenhao 接口不可用时显式 stub）。
- **M5-02 员工日报 Dify 输入适配**：只读聚合指定统计日的 `sql_stats`、已提交员工日报 `reports_json` 与 `unsubmitted_count`，供 Dify 工作流做文字归纳；不在服务内调用模型，不生成或推送 Dify 报告。
- **M5-03 / M5-05 / M5-01 / M5-04 取数适配**：分别准备员工日报周汇总、投诉周报、客户经营月分析、学生心理健康周报的 `date_range`、`sql_stats` 与对应材料字符串，供已生成的四份 Dify YAML 使用；只读、默认拒绝越权，材料先脱敏/匿名化。
- **M5-08 指标注册表与看板**：45 个静态注册指标、参数化只读 SQL 模板、指标评估接口，以及看板配置预览/保存/查询/更新/取数；看板复用 `report_schedule` 但以 `config_kind='dashboard'` 与真实调度隔离。配套前端位于 `frontend/junjie_web/`，四类域母版和自定义看板都有实际页面，支持历史趋势、口径说明、确认后保存及按需 AI 解读。

| 项目 | 说明 |
| :--- | :--- |
| 服务目录 | `backend/junjie_service/` |
| 分支 | `feat/junjie` |
| 服务端口 | `8005` |
| 基路径 | M3-06：`/api/junjie/org`；其它接口：`/api/junjie/report`（M5-06、M5-03/05/01/04 输入、看板配置读取、AI 解读与 M5-08 评估需服务端 `X-User-Id`；M5-07、M5-02 原只读输入、公开注册表和看板工作区能力清单不需该头） |
| 响应格式 | `{"code": 0, "message": "ok", "data": ...}` |

## 1. 快速启动

环境：Python 3.11+、MySQL 8.0（已导入团队 `base_sql` / `base_seed`，并已执行本模块的 `sql/junjie_ddl.sql`、`sql/junjie_seed.sql` 与本地演示用 `sql/junjie_m5_08_seed.sql`）。前端另需 Node.js 20+。

```powershell
# 在仓库根目录
cd backend\junjie_service

# 首次使用：安装依赖
python -m pip install -r requirements.txt

# 首次使用：配置本地数据库连接（.env 已 gitignore，不要提交）
Copy-Item .env.example .env
# 编辑 .env：按本机数据库填写 MYSQL_HOST / MYSQL_PORT / MYSQL_DATABASE / MYSQL_USER / MYSQL_PASSWORD

# 启动服务
python -m uvicorn main:app --host 127.0.0.1 --port 8005
```

启动后可访问：

- Swagger 文档：<http://127.0.0.1:8005/docs>
- 健康检查：<http://127.0.0.1:8005/health>

前端启动（另一个终端；Vite 把 `/api` 代理到本机 `127.0.0.1:8005`）：

```powershell
cd frontend\junjie_web
npm.cmd install
npm.cmd run dev   # http://127.0.0.1:5178
```

配置优先级：**进程环境变量 > `backend/junjie_service/.env` > 仓库根目录 `.env`**：

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `MYSQL_HOST` | `127.0.0.1` | MySQL 地址 |
| `MYSQL_PORT` | `3306` | MySQL 端口 |
| `MYSQL_DATABASE` | `education_service` | 数据库名 |
| `MYSQL_USER` | `root` | 数据库用户 |
| `MYSQL_PASSWORD` | 空 | 数据库密码 |
| `REPORT_SCHEDULER_ENABLED` | `true` | 是否在服务进程内启动 APScheduler；设为 `false` 时不启动，`/health` 的 `report_scheduler.enabled=false` |
| `REPORT_TIMEZONE` | `Asia/Shanghai` | 定时任务与统计日的时区（IANA 时区名） |
| `NOTIFICATION_BASE_URL` | 空 | wenhao 服务基址（如 `http://127.0.0.1:8004`）；为空时失败通知走显式 stub |
| `NOTIFICATION_SEND_PATH` | `/api/wenhao/notify/send` | wenhao 通知发送接口路径 |
| `NOTIFICATION_SERVICE_TOKEN` | 空 | 可选；非空时以 `Authorization: Bearer <token>` 调用通知接口 |
| `NOTIFICATION_TIMEOUT_SECONDS` | `3.0` | 调用通知接口的超时秒数 |
| `DIFY_M5_08_API_URL` | 空 | M5-08 通用分析工作流的完整 Dify `/v1/workflows/run` 地址；与下一项同时非空才启用 AI 解读 |
| `DIFY_M5_08_API_KEY` | 空 | 该 Dify 应用的 API Key；只从环境读取，不写入响应或仓库 |
| `DIFY_M5_08_TIMEOUT_SECONDS` | `45.0` | 按需 AI 解读的上游请求超时秒数 |

README 中既有验收记录使用本地 MySQL 8.0 的 `127.0.0.1:3307/education_service` 和 `http://127.0.0.1:8005`。部署时请按实际环境改 `.env`，不要把本地验收脚本当作生产初始化工具。

## 2. 数据库脚本

脚本位于仓库根目录 `sql/`（本分支当前新增以下文件）：

```powershell
# 在仓库根目录；按本机 MySQL 客户端参数替换连接项
mysql -h 127.0.0.1 -P 3307 -u root -p education_service < sql\junjie_ddl.sql
mysql -h 127.0.0.1 -P 3307 -u root -p education_service < sql\junjie_seed.sql
# 本地/测试/演示环境才执行：补齐 M5-02 日报输入验收数据
mysql -h 127.0.0.1 -P 3307 -u root -p education_service < sql\junjie_m5_02_seed.sql
# 本地/测试/演示环境：四套 M5-08 域母版看板；可重复执行，不覆盖已有同名同类型看板
mysql -h 127.0.0.1 -P 3307 -u root -p education_service < sql\junjie_m5_08_seed.sql
```

执行前请确保 `education_service` 已导入团队 `base_sql` 与 `base_seed`。

### 2.1 DDL（`sql/junjie_ddl.sql`）

- `sys_organization` 是 junjie 负责的表，仅新增一列：
  - `duty VARCHAR(500) DEFAULT NULL COMMENT '部门职能'`
  - 使用 `information_schema.COLUMNS` 检查列是否存在，已存在则跳过；重复执行安全。
- 新建 `org_position` 表保存员工岗位：

| 列 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `BIGINT UNSIGNED AUTO_INCREMENT` | 主键 |
| `user_id` | `BIGINT UNSIGNED NOT NULL` | 员工 `sys_user.id`，唯一键 `uk_user_id` |
| `position_name` | `VARCHAR(64) NOT NULL` | 岗位名称 |
| `job_duty` | `VARCHAR(500) DEFAULT NULL` | 岗位职责 |
| `create_time` | `DATETIME` | 创建时间 |
| `update_time` | `DATETIME` | 更新时间 |

`org_position` 无物理外键，关联关系在应用层维护。**不修改 `sys_user` 的表结构，也不写入 `sys_user` 数据。**

- M5-07 仅对 junjie 名下的 `report_generation` 新增一列：
  - `sql_stats JSON DEFAULT NULL COMMENT 'M5-07 SQL 指标与校验快照（JSON）'`
  - 同样先查 `information_schema.COLUMNS`，列已存在则跳过；不修改既有列、不改写历史行；重复执行安全。
- M5-06 在 junjie 名下两张报告表**仅追加新列**（均先查 `information_schema.COLUMNS`，存在则跳过）：
  - `report_generation`：`version_no`、`is_formal`、`is_current`、`source_report_id`、`trigger_source`、`schedule_id`、`template_config`、`department_scope`、`confirmed_by`、`confirmed_at`、`notification_status`、`notification_error`；
  - `report_schedule`：`schedule_name`、`template_config`、`department_scope`。
  - 原有列、原 30 条历史报告和 8 条历史调度不被改写；历史报告的 `is_formal=0,is_current=0` 仅表示尚未按新流程归档，不会自动成为正式版或可导出件。DDL 连续执行两次均通过。
- M5-08 复用 junjie 自己的 `report_schedule` 存储看板配置，只追加两个带安全默认值的列，不新建表、不改报告数据：
  - `config_kind VARCHAR(16) NOT NULL DEFAULT 'report'`：`report` 表示原报告调度；`dashboard` 表示看板配置。
  - `dashboard_config JSON DEFAULT NULL`：看板标题/描述/组件顺序/筛选/刷新频率，写入时附 `schema_version='junjie.m5-08.dashboard.v1'` 与 `registry_schema_version='junjie.m5-08.metrics.v1'`。
- 本地两次执行 DDL：第二次两个新列均已存在并跳过；8 条既有调度 `config_kind='report'` 且 `dashboard_config IS NULL`，`report_generation` 仍 30 行。
- 本地另执行 `sql/junjie_m5_08_seed.sql` 两遍，新增且仅新增 4 条 `config_kind='dashboard'` 母版（id 9–12，分别为客户经营 8 个、周报 7 个、投诉 8 个、心理 7 个组件）；原 8 条报告调度仍为 `config_kind='report'`、`dashboard_config IS NULL`，`report_generation` 仍 30 行。种子是演示数据，是否用于生产需单独确认。

### 2.2 种子（`sql/junjie_seed.sql`）

- 仅对缺失的部门行用 `INSERT IGNORE` 写入演示用 `duty` 职能说明（既有部门行不更新）；
- 仅对缺失的 `org_position` 写入 11 名在职员工（`user_type='employee'`）的岗位，覆盖 8 个不同岗位名称；
- 使用 `INSERT IGNORE` 和显式主键，重复执行不产生重复记录；
- **不执行任何 UPDATE / DELETE**：2026-12-19 审查已撤掉早先的“空 `duty` 回填”语句。若 `base_seed` 已插入 15 个部门且 `duty` 为空，种子执行后仍为空，由数据负责人评审后单独维护；种子不再越权修补公共基础数据。

当前种子口径：空库按顺序执行 `base_seed` 后为空 `duty`，执行 `junjie_seed.sql` 仍为空；`org_position` 只补缺失的 11 行。生产是否补组织数据由管理员决定，不能把种子的行数当永久基线。

M5-07 不新增种子数据；其指标口径直接来自基础库的 `employee_daily_report` 等表。本地验证时连续执行 DDL 两次均通过，并实测 `report_generation.sql_stats` 可写入、可读回合法 JSON。

### 2.3 M5-02 日报验证数据（`sql/junjie_m5_02_seed.sql`）

- 这是独立的 **本地/测试/演示/培训数据种子**，不修改团队 `base_seed` 或已有 `junjie_seed.sql`；**不建议直接在真实生产库执行**。M5-02 不需要新增表或列，所以无额外 DDL。
- 可重复执行：脚本用事务包裹。仅对缺失行用显式主键 + `INSERT IGNORE` 补齐 5 个角色、15 个部门和 12 个内部账号（管理员 + 11 名员工）；已存在账号/密码/部门/角色保持原样，不写既有行。
- **不再 DELETE / UPDATE / 使用 ON DUPLICATE KEY UPDATE 清理或抢占自然键**。11 名在职员工 × 5 个工作日的 55 条演示日报固定写入独立预留主键 `900001..900055`、专用日期 `2027-02-01..2027-02-05`（周一至周五），全部 `INSERT IGNORE` + 显式主键：新库补入；主键或唯一自然键已存在则跳过，不覆盖人工修改、不占用基线日期。`create_time`/`update_time` 规律与早先样例一致，草稿、无风险占位、真实风险条目均保留。演示日期的统计口径应执行后按接口实测，不再沿用原 `2026-11-02..06` 的旧数字。
- 注意：旧版脚本曾删除 `2026-11-02..06` 带旧模板标记的占位日报并把该周补成每工作日 11 条，也曾在自然键冲突时静默跳过导致有效行不足。该行为已被视为破坏性/不确定性设计而移除；新脚本不会恢复旧版已删除的数据，也不保证旧库该历史周仍满足 11 人/天。
- 2026-12-19 修复后在隔离临时库（验证后已删除，未改本地演示库）按以上顺序实测：`base_sql -> base_seed -> junjie_ddl -> junjie_seed` 后 `employee_daily_report=120`（其中 `2026-11-02..06` 为 70 行）、`sys_user=70`、`sys_organization=15`、`sys_role=5`；首次执行新 `junjie_m5_02_seed.sql` 后总数为 175，新增 55 行全部在 `2027-02-01..05`（每个工作日 11 行、11 名不同员工，主键 900001..900055），原 `2026-11-02..06` 的 70 行未动。故意修改其中一条演示日报后重跑第二遍：总数仍 175、旧周仍 70、新日期仍 55、人工修改保留；`sys_user/sys_organization/sys_role` 仍为 70/15/5 且未覆盖。新演示日期的接口统计值须按修复后本地库实测，不沿用旧日期样例。引入 M5-08 后的旧验收基线仅作历史记录。

## 3. 接口

### 3.1 组织树 `GET /api/junjie/org/tree`

按 `sort_order ASC, id ASC` 返回启用组织（`sys_organization.status=1`）的嵌套树。根节点只有一个，`children` 递归嵌套；每个节点包含：

`id, org_name, parent_id, parent_name, org_level, duty, manager_id, manager_name, sort_order, member_count, children`

- `member_count` 由 SQL 统计该部门在职员工数；
- `manager_name` 可解析管理员（如根节点负责人 `系统管理员`），但管理员不进入员工列表/员工搜索/人数统计；
- 不返回联系方式或任何 `sys_user` 敏感列。

示例（已截断）：

```json
{
  "code": 0,
  "message": "ok",
  "data": [
    {
      "id": 1,
      "org_name": "粤教服务（广东教育国际交流服务中心）",
      "parent_id": null,
      "org_level": 1,
      "duty": "统筹公司教育服务战略、经营计划、资源协同与品牌管理……",
      "manager_id": 1,
      "manager_name": "系统管理员",
      "sort_order": 1,
      "member_count": 0,
      "children": [
        {
          "id": 2,
          "org_name": "国际留学与市场销售部",
          "parent_id": 1,
          "org_level": 2,
          "manager_name": "张经理",
          "member_count": 2,
          "children": []
        }
      ]
    }
  ]
}
```

### 3.2 模糊搜索 `GET /api/junjie/org/search?q=`

`q` 必填，1–50 字符，首尾空白会去掉；全为空白时返回 HTTP 200、`code=4001`、`message="搜索关键词不能为空"`。`LIKE` 的 `%`、`_`、`!` 会按字面量匹配（使用 `ESCAPE '!'`），不会把用户输入当作通配符或 SQL。

| 返回分组 | 搜索字段 |
| :--- | :--- |
| `departments` | 启用组织的 `org_name`、`duty` |
| `employees` | 在职员工的 `real_name`、`department`、`position_name`、`job_duty` |

返回结构：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "query": "顾问",
    "departments": [],
    "employees": [
      {
        "user_id": 4,
        "real_name": "陈顾问",
        "department": "双元制与新加坡项目组",
        "position_name": "国际项目顾问",
        "job_duty": "负责双元制与新加坡项目咨询、申请规划、材料指导及学员跟进。",
        "contact_info": "138****0004",
        "wecom_userid": "wecom_emp_04"
      }
    ],
    "department_total": 0,
    "employee_total": 6
  }
}
```

（实际返回 6 名员工，按部门、员工 id 升序；示例只列第一人并截断。）

### 3.3 部门详情与成员 `GET /api/junjie/org/departments/{id}`

`id` 为 `sys_organization.id`，正整数。仅返回启用部门：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "department": {
      "id": 2,
      "org_name": "国际留学与市场销售部",
      "parent_id": 1,
      "parent_name": "粤教服务（广东教育国际交流服务中心）",
      "org_level": 2,
      "duty": "负责国际留学市场拓展、招生咨询、客户转化、销售目标管理与渠道合作。",
      "manager_id": 2,
      "manager_name": "张经理",
      "sort_order": 2,
      "member_count": 2
    },
    "members": [
      {
        "user_id": 2,
        "real_name": "张经理",
        "department": "国际留学与市场销售部",
        "position_name": "市场销售经理",
        "job_duty": "负责国际留学市场销售团队管理、招生目标拆解、重点客户与渠道关系维护。",
        "contact_info": "138****0002",
        "wecom_userid": "wecom_emp_02"
      }
    ]
  }
}
```

（实际成员为 2 人，按员工 id 升序；示例只列第一人并截断。）部门不存在、已停用或 id 非法时均返回 HTTP 200、`code=4001`。

### 3.4 统计 `GET /api/junjie/org/stats`

三个数值均在 MySQL 内用 `COUNT(*)` 计算，**没有模型估算**：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "department_count": 15,
    "position_count": 8,
    "employee_count": 11
  }
}
```

| 字段 | SQL 口径 |
| :--- | :--- |
| `department_count` | `sys_organization` 中 `status=1` 的部门数 |
| `position_count` | 与在职员工关联的 `org_position.position_name` 去重后的非空岗位数（SQL `GROUP BY` 子查询后 `COUNT(*)`） |
| `employee_count` | `sys_user` 中 `user_type='employee' AND status='normal'` 的在职员工数 |

种子数据的预期值：**15 个部门、8 个岗位、11 名在职员工**；若后续维护了组织/岗位/员工数据，数值会随 SQL 结果变化，不是接口常量。

> `org_position` 的岗位名称重复时，`position_count` 按去重后的岗位名称计数（当前 11 名员工去重后为 8 个岗位）。

## 4. M5-07 智能报告数据底座

### 4.1 接口一览

| 方法与路径 | 说明 |
| :--- | :--- |
| `GET /api/junjie/report/metrics/daily?report_date=YYYY-MM-DD` | 计算当日员工日报汇总指标，并返回每个指标的钻取地址、校验结果和环比告警 |
| `GET /api/junjie/report/drilldown?metric_key=<key>&report_date=YYYY-MM-DD` | 按指标同一口径反查原始只读记录 |
| `POST /api/junjie/report/daily-summary` | 计算并写入一条日报汇总留痕快照 |
| `GET /api/junjie/report/daily-summary/{report_id}` | 按 `report_generation.id` 读取已留痕快照 |

示例（2026-11-02 为本地基础种子数据中的日期）：

```powershell
$base = 'http://127.0.0.1:8005/api/junjie/report'
Invoke-RestMethod "$base/metrics/daily?report_date=2026-11-02"
Invoke-RestMethod "$base/drilldown?metric_key=unsubmitted_list&report_date=2026-11-02"
Invoke-RestMethod -Method Post -Uri "$base/daily-summary" -ContentType 'application/json' -Body '{"report_date":"2026-11-03","generated_by":8}'
Invoke-RestMethod "$base/daily-summary/34"
```

`report_date` 必填，必须是有效的 `YYYY-MM-DD` 日期；API 层非法格式返回 `code=4001`。环比基线固定为**上一自然日**（不是上一条有数据的日报）；没有上一日数据时不会跨日找基线。

### 4.2 统一 SQL 指标层与口径

`metrics/daily` 的 `data` 包含 `report_date, previous_date, metrics, validation`。每个指标对象统一为：

| 字段 | 说明 |
| :--- | :--- |
| `metric_key` | 指标键，固定 7 个，不接受调用方传入自定义 SQL |
| `value` | 指标值；`unsubmitted_list` 为员工对象数组，其余为数值 |
| `unit` | `人`、`%`、`条` 或 `人`（名单） |
| `formula` | 口径说明（与 SQL 实现对应） |
| `source_table` | 只读来源表 |
| `time_range` | `{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}`，均为当日 |
| `drilldown_query` | `/api/junjie/report/drilldown?...` 同口径钻取地址 |

七个指标：

| `metric_key` | 单位 | 口径 | 来源 |
| :--- | :--- | :--- | :--- |
| `due_count` | 人 | `sys_user.user_type='employee' AND status='normal'` 且 `department` 匹配启用组织 `sys_organization.org_name` 的去重人数 | `sys_user + sys_organization` |
| `submitted_count` | 人 | 应交员工中，当日 `status='submitted'` 的去重人数 | `employee_daily_report + sys_user + sys_organization` |
| `unsubmitted_count` | 人 | 应交员工中不存在当日 `status='submitted'` 日报的人数（`NOT EXISTS`） | 同上 |
| `supplement_count` | 人 | 应交员工当日 `status='submitted'` 且 `DATE(create_time) > report_date` 的去重人数 | 同上 |
| `submission_rate` | % | `ROUND(submitted_count / due_count * 100, 2)`；`due_count=0` 时取 0.00 | 同上 |
| `risk_count` | 条 | 应交员工当日 `status='submitted'` 日报的 `risks` JSON 数组元素总数；剔除“无重大风险/无风险/无/无异常/正常/none/n/a/na/null/-”等占位项；同一条日报有多个风险则计多条 | `employee_daily_report + sys_user + sys_organization` |
| `unsubmitted_list` | 人 | 应交员工减去当日已提交员工，返回 `user_id, real_name, department, organization_id, org_name`，按 `user_id` 升序 | `sys_user + sys_organization + employee_daily_report` |

2026-11-02 的本地实测值：`due_count=11`、`submitted_count=5`、`unsubmitted_count=6`、`supplement_count=5`、`submission_rate=45.45`、`risk_count=2`、`unsubmitted_list` 6 人（`[2,4,8,10,12,14]`）。因上一自然日 2026-11-01 没有日报，返回 `validation.status="warning"` 及 `NO_BASELINE_DATA`，不计算环比。

所有指标 SQL 都是服务内的静态 `SELECT`（无 `SELECT *`、无用户可拼接的 SQL），日期用 `%s` 绑定；服务仅在 MySQL 中统计，不做模型估算，也不把整张日报正文 `raw_content/content` 暴露给指标或钻取响应。

### 4.3 数据校验与异常提示

`validation` 统一包含 `status, errors, warnings, alerts, threshold_percent, row_counts`。

| 状况 | 返回 | 是否保存快照 |
| :--- | :--- | :--- |
| 当日无日报记录（空表/零条） | `code=0`，`validation.status="warning"`，`warnings=[{code:"EMPTY_DAILY_REPORT", ...}]`；应交名单仍按组织在职员工计算，已提交/补交/风险为 0，未交人数与名单为应交且未交员工，提交率 0.00；不计算环比 | 是（warning 随快照留痕） |
| 上一自然日无数据 | 环比不计算，`warnings` 含 `NO_BASELINE_DATA` | 是 |
| 上一自然日校验不通过 | 本期自身指标照常计算；环比不计算，`warnings` 含 `BASELINE_INVALID`（附 `baseline_errors`） | 是 |
| 当日行缺失必填值 / `risks` 不是 JSON 数组 | `code=4001`，`message="日报数据校验未通过，已拦截"`，`data.validation.status="blocked"`，`errors` 含 `MISSING_REQUIRED_VALUES` 及明细（`id, employee_id, missing_fields`） | 否 |
| 当日时间戳倒挂 | 同上，`errors` 含 `TIMESTAMP_INVERSION` 及明细；判定为 `DATE(create_time) < report_date` 或 `update_time < create_time` | 否 |
| 环比暴涨/暴跌超过 300% | `alerts` 非空，`validation.status="warning"`；只有 `alerts` 时仍返回指标并允许留痕 | 是（alert 随快照留痕） |

环比只对六个标量指标计算（不含 `unsubmitted_list`），阈值常量 `300.0`：

- 上涨：`(本期 - 上期) / 上期 * 100 > 300`，`direction="up"`，`change_percent` 为该值；
- 由于非负指标的标准环比最低只能到 -100%，下跌除标准 `change_percent` 外，还明示 `drop_percent=(上期 - 本期) / 本期 * 100`，超过 300 时按暴跌告警，`direction="down"`；
- 上期为 0、本期大于 0 时，标准涨幅无有限百分比，仍按零基数异常增长告警，`change_percent=null`；
- 上期大于 0、本期降为 0 时，按极端下跌告警，`drop_percent=null`。

告警项字段：`metric_key, previous, current, change_percent, threshold_percent, direction, message`；下跌告警另有 `drop_percent`（极端归零时为 `null`）。

### 4.4 钻取

`GET /api/junjie/report/drilldown` 的 `metric_key` 只接受上表七个键，且 `report_date` 与指标查询相同。钻取先执行与指标相同的当日校验；校验不通过同样以 `code=4001` 拦截。返回结构为：

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "metric_key": "unsubmitted_list",
    "report_date": "2026-11-02",
    "items": [
      {
        "user_id": 2,
        "real_name": "张经理",
        "department": "国际留学与市场销售部",
        "organization_id": 2,
        "org_name": "国际留学与市场销售部"
      }
    ],
    "total": 6,
    "validation": {"status": "ok", "row_count": 14, "warnings": []}
  }
}
```

（示例只列名单第一人。）七个键的 `total` 必须与对应指标 `value` 同口径：`unsubmitted_list`/`unsubmitted_count` 返回同名单；`due_count` 返回应交员工；`submitted_count`/`supplement_count` 返回员工提交记录；`submission_rate` 返回全部应交员工及 `submitted` 标记（`total=due_count`，不是百分比数值）；`risk_count` 每个风险数组元素一行（`risk_item` 字段），不返回日报正文。

### 4.5 留痕：`sql_stats` 快照

`POST /api/junjie/report/daily-summary` 的 JSON 请求体只接受：

| 字段 | 必填 | 约束 |
| :--- | :--- | :--- |
| `report_date` | 是 | 有效日期 `YYYY-MM-DD` |
| `generated_by` | 否 | 正整数，写入 `sys_user.id` 对应的生成人；不传写 `NULL` |

请求体未知字段、`generated_by` 非正整数/非整数等由 API 统一返回 `code=4001`。每次成功写入新增一条快照（不覆盖历史行）。成功写入的列：

- `report_type="daily_summary"`、`report_title="员工日报汇总（YYYY-MM-DD）"`、`period_start=period_end=report_date`、`status="completed"`、`generated_by` 如请求；
- `report_content`：JSON 字符串，包含 `report_type, report_date, metrics`（键值映射）与 `validation_status`；
- `sql_stats`：JSON 列，`schema_version="junjie.m5-07.v1"`，包含 `generated_at`（UTC，ISO8601，Z 结尾）、`report_date, previous_date, metrics`（完整统一指标对象，含口径/来源/钻取地址）、`validation`（errors/warnings/alerts/row_counts）；
- 校验被拦截（缺失/倒挂）时返回 `code=4001` 且**不插入**报告行。

POST 成功返回 `report_id, report_type, report_title, report_date, status, generated_at, generated_by, created_at, metrics, validation, sql_stats`。`GET /daily-summary/{report_id}` 读取 `report_generation` 中 `report_type='daily_summary'` 的行，原样返回表列，并将 `report_content`、`sql_stats` 解析为 JSON 对象；不存在或不是本模块日报快照时返回 `code=4001`、`message="日报汇总快照不存在"`。

2026-12-18 本地实测：对 2026-11-03（校验 ok）生成快照成功，落库后直接查询 `report_generation` 可读到 `status='completed'`、`sql_stats` 为合法 JSON；对 warning 日 2026-11-05 也可保存并在详情中读回 `validation.status="warning"`；对 blocked 日 2026-11-04 的查指标/钻取/生成均返回 `code=4001` 且报告表行数不增加。

## 5. M5-06 报告通用能力

M5-06 直接复用 M5-07 的 `_build_daily_result` 指标计算与 `junjie.m5-07.v1` 快照，不另算一套口径。**当前自动生成仅支持 `daily_summary` 且仅支持全公司口径**（`department_scope` 留空）；其余报告类型的历史行可读，但定时任务会标记 `supported=false`、不会注册到调度器，预览/定时运行会返回 `code=4001`。M5-06 新接口统一使用 `X-User-Id` 识别操作人；原 M5-07 四个接口保持兼容，不产生正式版、不可导出，仅建议在内部/调试使用。

### 5.1 报告状态与版本

`report_generation` 新增列含义：

| 列 | 含义 |
| :--- | :--- |
| `version_no` | 同一口径谱系（`report_type + period_start + period_end + department_scope`）内的正式版本号；草稿/失败行为 `0` |
| `is_formal` / `is_current` | 是否正式版 / 是否为该谱系当前有效版本（`1/0`）；同一谱系最多一条 `is_current=1` |
| `source_report_id` | 重跑来源报告 id；预览为空 |
| `trigger_source` | `manual_preview`、`manual_rerun`、`manual_schedule`、`scheduled` |
| `schedule_id` | 定时/立即运行来源的 `report_schedule.id` |
| `template_config` | 标题/副标题/页脚的模板覆盖 JSON |
| `department_scope` | 归属部门；当前 `daily_summary` 只允许 `NULL`=全公司 |
| `confirmed_by` / `confirmed_at` | 确认人 / 确认归档时间 |
| `notification_status` / `notification_error` | 失败通知结果（`sent`/`failed`/`partial`/`stub`）及错误摘要 |

| 阶段 | `status` | `is_formal` | `is_current` | `version_no` | 可查看 | 可导出 | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 草稿 | `completed` | 0 | 0 | 0 | 有生成权限的角色 | 否 | 预览或重跑生成，不进入正式版本 |
| 正式版 | `completed` | 1 | 1 或 0 | >=1 | 按角色/部门 | 仅 `is_current=1` | 确认后生效；被新版本取代后仍是历史正式版 |
| 失败 | `failed` | 0 | 0 | 0 | 有生成权限的角色 | 否 | `error_message` 记录失败原因，并尝试通知 |

- 预览、重跑**不会**修改已有正式版，只新增草稿。
- 确认草稿时在事务中为该谱系分配 `max(version_no)+1`，把旧当前版 `is_current=0`（保留 `is_formal=1`），再把草稿置为 `is_formal=1,is_current=1` 并写 `confirmed_by/confirmed_at`。重复确认、确认失败行或确认历史非当前草稿会被拒绝。
- 历史正式版仍可在报告列表中查到，但导出仅允许当前有效版；可再次从任一可见来源报告“重跑”生成新的草稿。
- 草稿、失败行不被删除，构成版本历史的一部分。

### 5.2 接口一览（均以 `/api/junjie/report` 为前缀）

除原 M5-07 接口外，以下 M5-06 接口均需请求头 `X-User-Id: <sys_user.id>`（缺失/非法/无权限返回 HTTP 200、`code=4003`；参数错误返回 HTTP 200、`code=4001`）：

| 方法与路径 | 说明 |
| :--- | :--- |
| `POST /preview` | 根据模板生成预览草稿；请求体 `{report_type?, report_date, department_scope?, template_config?}`，`report_type` 默认 `daily_summary` |
| `POST /reports/{report_id}/rerun` | 同口径重跑生成新草稿；请求体可为空或 `{template_config?}`；不传模板则继承来源报告 |
| `POST /reports/{report_id}/confirm` | 确认草稿并归档为下一正式版本 |
| `GET /reports` | 报告列表/历史；查询参数 `report_type,status,is_formal,is_current,department_scope,start_date,end_date,page,page_size`，默认 `page=1,page_size=20`；按 id 倒序；列表不含 `report_html/sql_stats` |
| `GET /reports/{report_id}` | 报告详情（含 `report_content, report_html, sql_stats, sql_caliber` 与 `permissions`）；草稿可由具备生成权限者查看，历史正式版可查，团队负责人仅能看本部门正式当前版 |
| `GET /reports/{report_id}/export?export_format=pdf|xlsx` | 下载当前有效正式版；兼容 `format=pdf|xlsx|excel`；返回二进制附件而非 JSON 包裹 |
| `GET /schedules` | 调度列表；查询参数 `report_type,status,page,page_size`；返回 `supported/supported_note/next_run_time` |
| `GET /schedules/{schedule_id}` | 调度详情 |
| `POST /schedules` | 新建调度；请求体 `{report_type, schedule_name?, schedule_cron, recipients:[int...], status?:0|1, template_config?, department_scope?}`，`status` 默认 1 |
| `PATCH /schedules/{schedule_id}` | 局部更新调度：`report_type,schedule_name,schedule_cron,recipients,status,template_config,department_scope` 中任意非空子集；修改后立即重载内存中的调度作业 |
| `POST /schedules/{schedule_id}/run` | 立即运行一次启用的受支持调度（需管理权限）；当次按当前日期生成正式版并更新 `last_run_time` |

调用示例（PowerShell；`X-User-Id=1` 为管理员）：

```powershell
$base = 'http://127.0.0.1:8005/api/junjie/report'
$admin = @{ 'X-User-Id' = '1' }
$previewBody = @{
  report_type = 'daily_summary'
  report_date = '2026-11-02'
  template_config = @{ title = '员工日报汇总（2026-11-02）'; subtitle = '统计口径与明细可追溯'; footer = 'junjie_service' }
} | ConvertTo-Json -Depth 5
$draft = Invoke-RestMethod -Method Post -Uri "$base/preview" -Headers $admin -ContentType 'application/json; charset=utf-8' -Body $previewBody
$rid = $draft.data.id
Invoke-RestMethod -Method Post -Uri "$base/reports/$rid/confirm" -Headers $admin
Invoke-WebRequest -Uri "$base/reports/$rid/export?export_format=pdf" -Headers $admin -OutFile '.\daily-report.pdf'
Invoke-WebRequest -Uri "$base/reports/$rid/export?export_format=xlsx" -Headers $admin -OutFile '.\daily-report.xlsx'
Invoke-RestMethod -Method Post -Uri "$base/schedules" -Headers $admin -ContentType 'application/json; charset=utf-8' -Body (@{
  schedule_name = '工作日日报'; report_type = 'daily_summary'; schedule_cron = '0 19 * * 1-5'; recipients = @(2, 8); status = 1
} | ConvertTo-Json)
```

### 5.3 生成失败与通知

- 预览/重跑/调度在生成阶段发生数据校验拦截（如 2026-11-04 的时间戳倒挂）或其他异常时，**先落一条失败行**：`status='failed'`、`error_message` 记录具体原因、`version_no=0,is_formal=0,is_current=0`，保留 `report_type/period/schedule_id/source_report_id/template_config/department_scope` 便于追溯；然后发送失败通知并更新该行的 `notification_status/notification_error`，最后向调用方返回非 0 统一错误（`data` 含 `report_id,status='failed',error_message,notification_status,notification_error,notification_results`）。这时 `POST /preview` 的数据拦截响应 `data.report_id` 是失败行 id，不是可确认草稿。
- 通知复用 wenhao 的 `POST /api/wenhao/notify/send`：JSON 含 `user_id, notification_type='report_failed', title, content, target_url, channels=['system','wechat'], related_type='report_generation', related_id`。junjie 只调用 HTTP 接口，不直接写 `notification_log`；免打扰/重试由 wenhao 负责。
- `NOTIFICATION_BASE_URL` 为空时不发送 HTTP，返回并落库 `notification_status='stub'`（`notification_error` 明确说明接口未配置、仅留存 stub 告警），不伪装已通知；配置后按 recipient 逐个发送，2xx 且业务返回成功记为 `sent`，全部失败为 `failed`，部分成功为 `partial`。通知本身失败不回滚已落库的失败行。
- 调度触发时通知对象为 `report_schedule.recipients`；手动预览/重跑通知操作人；手动立即运行通知调度接收人并含操作人。未配置真实 wenhao 地址时的联调结果为 `stub`。

### 5.4 报告头口径与导出

- 每条 M5-06 报告（草稿/正式/失败行外的成功生成）的 `report_content.header.sql_caliber` 顶层与详情 `sql_caliber` 均包含：`caliber_version='junjie.m5-07.v1'`、`statistical_window`（`start/end/start_at/end_at/timezone/comparison_start/comparison_end`）、`source_tables`（当次指标涉及的源表列表）、`formulas`（七个指标各自的 `metric_key/formula/source_table`）、`scope`、`notes`。`sql_stats` 仍保存完整 M5-07 指标+校验快照，并在顶层带 `sql_caliber`。
- 模板字段均可选：`title` 默认 `员工日报汇总（YYYY-MM-DD）`，`subtitle` 默认 `员工日报指标快照 · 统计口径与明细可追溯`，`footer` 默认 `数据来源：教育服务系统 · junjie_service 自动生成`；空白字符串会被忽略并回退默认值。标题/副标题/页脚同时写入 `report_title`、`report_content.header`、`report_schedule.template_config`，不改变底层指标口径。
- **导出仅允许当前有效正式版**（`status='completed' && is_formal && is_current`）；草稿、失败行、历史非当前版返回 `code=4001`，无导出权限返回 `code=4003`。导出成功返回 `Content-Disposition: attachment; filename="junjie_report_<id>_<type>_<date>.<fmt>"`。
- PDF：A4 排版，含标题/副标题/页脚、报告元信息、完整统计口径表（时间窗口、来源表、公式）、指标表、要点、校验告警；中文字体优先 Windows 微软雅黑等，缺失时回退 reportlab 内置 CID 宋体。
- Excel：工作表 `报告概览`（报告头、完整 `sql_caliber`、指标、校验告警）、`指标明细`，存在未提交名单时另有 `未提交名单`。两类导出文件在生成时均从当前数据库报告内容重新渲染，不使用另存的静态文件。

### 5.5 权限（简单可用版）

身份从 `X-User-Id` 对应 `sys_user.id` 关联 `sys_role` 在服务端解析：必须是 `status='normal'` 的内部员工/管理员且角色启用；学生、禁用账号、无效 id 一律 `code=4003`。请求体/查询参数不能伪造角色或部门；管理员可查全部，其他角色受下列矩阵约束：

| 角色（种子） | 可查看 | 导出 | 生成/确认/重跑 | 调度 |
| :--- | :--- | :--- | :--- | :--- |
| `admin` 管理员（id 1） | 全部报告 | 全部当前正式版 | 全部（当前仅 `daily_summary` 可自动生成） | 全部查看/新建/修改/立即运行 |
| `manager` 经理（id 2、8） | 类型 `customer_ops,daily_summary,weekly_summary,complaint_weekly`，且全公司或本部门 `department_scope` | 同可查看范围且为当前正式版 | 同可查看范围内的草稿/重跑 | 同类型+范围（本部门或全公司）可查看/新建/修改/立即运行 |
| `team_leader` 班主任（id 3、12、13） | 仅 `department_scope` 等于本部门且为正式当前版；类型映射：教务与学生服务部→`daily_summary/weekly_summary`，学生心理关怀中心→`psych_weekly`，售后与投诉处理组→`complaint_weekly` | 否 | 否 | 否（无查看/修改/运行） |
| `employee` 员工 / `student` 学生 | 否 | 否 | 否 | 否 |

实现位置 `services/report_permissions.py` 与 `services/report_workflow.py`。这是“网关注入用户 id + 服务端角色策略”的简单版本，不是完整登录/JWT 鉴权；生产部署应在可信网关后使用。原 M5-07 指标/钻取/留痕接口保持旧行为不加该头要求，仅用于内部调试和向后兼容。

### 5.6 定时任务与 APScheduler

- 服务 `lifespan` 在数据库 ping 成功后启动 `BackgroundScheduler`（`REPORT_SCHEDULER_ENABLED=false` 可关闭），关闭时优雅 `shutdown`。启动及每次调度 CRUD 后重载作业：只读取 `report_schedule.status=1` 且 `report_type='daily_summary'`、`department_scope IS NULL` 的行，按 `schedule_cron`（5 段：分 时 日 月 周）创建 `CronTrigger`，时区 `REPORT_TIMEZONE`；作业参数为 `coalesce=True, max_instances=1, misfire_grace_time=300, replace_existing=True`。被停用/未支持类型的种子调度（如 id 1、3、4、5、7、8）不会注册。
- `/health` 的 `report_scheduler` 返回 `enabled,running,timezone,job_count,jobs[{id,schedule_id,name,next_run_time}]`。本地种子只有 id 2（`0 17 * * 5`）与 id 6（`0 19 * * 1-5`）受支持，启动后 `job_count=2`；新建并启用受支持的调度后立即增加，停用/删除（本模块 API 不提供删除，仅停用）后移除。
- `schedule_cron` 必须是合法 5 段 Cron 且存在未来触发时间（例如 `0 0 31 2 *` 这类永不触发的表达式被拒绝，`code=4001`）；`recipients` 必须为 1..100 个去重、正整数且对应启用内部员工/管理员（非学生）；`status` 严格只接受整数 0/1（布尔值被拒绝）。管理员可建任意受支持类型/范围，经理只能操作自身权限内类型且范围为本部门或全公司；由于 `daily_summary` 仅支持全公司，经理给日报传非空 `department_scope` 会被拒绝。
- 每次触发在作业内调用 `execute_schedule`：按调度模板、接收人、当天（`REPORT_TIMEZONE` 的今天）生成并直接归档为新的正式当前版本（`trigger_source='scheduled'`、`generated_by/confirmed_by=NULL`），更新 `last_run_time`；同一调度重复触发会得到 v2/v3 等新版本并取代旧当前版。调度异常被统一捕获并记日志，不使调度器崩溃；生成失败会按 5.3 落失败行并通知。
- 联调：真实 APScheduler 每分钟任务在 2026-12-18 21:06:00 自动触发（59.5 秒内完成观察），生成 `report_type=daily_summary, status=completed, is_formal=1,is_current=1,version_no=1, trigger_source=scheduled, generated_by=NULL,confirmed_by=NULL, schedule_id=9`，`last_run_time` 已写、`sql_stats` 含 `sql_caliber`；随后停用并清理测试调度，恢复到 30 条报告/8 条调度。

## 6. M5-03 / M5-05 / M5-01 / M5-04 取数与 M5-08 指标/看板（0.5.0）

### 6.1 四个输入接口（只读，需 `X-User-Id`）

接口均在 `/api/junjie/report` 下。`report_date` 可取统计周期内任意一天：周报按所在**自然周（周一至周日）**，客户经营按所在**自然月**；`date_range` 返回 `开始日期~结束日期`。每个接口返回恰好三个字符串，可直接填入对应 Dify 开始节点的 `paragraph` 变量；接口不写 `report_generation`，不调用 Dify/模型。

| 接口 | 对应报告 | `report_date` 示例 | 返回的 `data` 键 | 权限 |
| :--- | :--- | :--- | :--- | :--- |
| `GET /api/junjie/report/m5-03-input?report_date=2026-11-08` | M5-03 周报 `weekly_summary` | `2026-11-02~2026-11-08` | `date_range, sql_stats, reports_json` | 管理员、经理 |
| `GET /api/junjie/report/m5-05-input?report_date=2026-11-29` | M5-05 投诉周报 `complaint_weekly` | `2026-11-23~2026-11-29` | `date_range, sql_stats, complaints_json` | 管理员、经理 |
| `GET /api/junjie/report/m5-01-input?report_date=2026-11-18` | M5-01 客户经营 `customer_ops` | `2026-11-01~2026-11-30` | `date_range, sql_stats, customers_json` | 管理员、经理 |
| `GET /api/junjie/report/m5-04-input?report_date=2026-12-13` | M5-04 心理周报 `psych_weekly` | `2026-12-07~2026-12-13` | `date_range, sql_stats, psych_records_json` | 管理员，或 `team_leader` 且部门为 `学生心理关怀中心` |

- 身份只信任 `X-User-Id`；缺失、停用/学生/不存在的账号、经理访问心理周报、其它班主任访问经营/投诉/周报、员工访问任何一类，均返回统一 `code=4003`；缺失/非法 `report_date` 返回 `code=4001`。
- `sql_stats` 是所有数字唯一主口径（紧凑 JSON 字符串）：包含该类型注册指标原值，以及 `period`、分布/趋势或样本说明。明细材料只负责文字归纳。数值在返回前与明细做对平校验（提交/补交/风险/未决/超期/高意向/情绪记录等），不一致则 fail-closed（HTTP 500、`code=5000`），不把矛盾数据交给模型。
- 下面样例均为本地数据实际返回（管理员工号 1），指标精度保持 SQL 原样。完整公式、来源表与前/本期比较窗口可从 M5-08 注册表或评估接口读取。

| 类型 | 实样指标值（紧凑列出） |
| :--- | :--- |
| M5-03 `weekly_summary`（2026-11-08） | `weekly_due_count=77`、`weekly_submitted_count=40`、`weekly_unsubmitted_count=37`、`weekly_submission_rate=51.95`、`weekly_supplement_count=11`、`weekly_reporting_employee_count=11`、`weekly_risk_item_count=11`、`weekly_previous_submitted_count=0`、`weekly_previous_submission_rate=0`、`weekly_submission_rate_wow=51.95`（百分点） |
| M5-05 `complaint_weekly`（2026-11-29） | `complaint_total=6`、`complaint_previous_total=4`、`complaint_mom_change_rate=50`、`complaint_pending_count=2`、`complaint_processing_count=1`、`complaint_resolved_count=2`、`complaint_closed_count=1`、`complaint_avg_resolution_hours=1`、`complaint_median_resolution_hours=1.0`、`complaint_satisfaction_avg=3.33`、`complaint_overdue_open_count=6`、`complaint_open_count=7`、`complaint_overdue_open_rate=85.71` |
| M5-01 `customer_ops`（2026-11-18） | `customer_total_leads=56`、`customer_previous_leads=24`、`customer_new_leads_mom_rate=133.33`、`customer_intent_leads=34`、`customer_signed_leads=12`、`customer_lost_leads=10`、`customer_lead_conversion_rate=21.43`、`customer_churn_rate=17.86`、`customer_avg_conversion_days=31.04`、`customer_follow_up_count=115`、`customer_potential_profile_count=21`、`customer_high_intent_profile_count=4` |
| M5-04 `psych_weekly`（2026-12-13） | `psych_checkin_count=14`、`psych_checkin_student_count=14`、`psych_avg_emotion_score=58`、`psych_previous_avg_emotion_score=56`、`psych_low_mood_tag_count=7`、`psych_alert_count=7`、`psych_open_alert_count=4`、`psych_high_alert_count=2`、`psych_high_open_alert_count=1`、`psych_high_risk_profile_count=10` |

各材料结构与口径：

- **M5-03 `reports_json`**：JSON 数组，仅本周应交在职员工 `status='submitted'` 的日报，按员工、日期排序；每条 `{employee_name, department, report_date, submitted_at, completed_today, risks, tomorrow_plan, is_supplement}`。`risks` 已剔除“无重大风险/正常/无/N/A”等占位词，正文掩码手机/邮箱；`sql_stats` 增加 `period, daily_trend`（7 天应交/实交/未交/补交/风险/提交率）、`employee_weekly_counts`、`materials_note`。2026-11-08 实样：`sql_stats=3181` 字符、`reports_json=9966` 字符（40 条，<12000）。空周（如 2026-12-02）返回 `reports_json="[]"`，应交仍为 77。
- **M5-05 `complaints_json`**：对象 `{period_complaints, carryover_open_complaints, overdue_open_complaints, anonymization}`；排序后的工单对象字段 `ticket_ref#, student_ref, category, title, content, detail, status, priority, satisfaction, solution, created_at, updated_at, age_hours_at_period_end, is_overdue_at_period_end`。仅筛选 `ticket_type='complaint'`；`student_ref` 为本次响应随机盐哈希（`匿名-8位hex`），不输出 `student_id`，手机/邮箱/长文本掩码截断。源表**无 `resolved_at`**，平均/中位处理时长以 `resolved/closed` 工单的 `update_time` 作代理并标口径；满意度仅统计非空；未决=周期结束仍 `pending/processing`，超期=截至周期结束创建时间严格超过 72 小时（包含往期遗留）。这些限制写入 `overdue_rule/duration_proxy_note/satisfaction_note`，AI 不得当成精确 SLA 自算。2026-11-29 实样：`sql_stats=1384`、`complaints_json=6156` 字符（周期 6 条、超期未决 6 条）。
- **M5-01 `customers_json`**：对象 `{signed_leads_sample, lost_leads_sample, high_intent_profiles_sample, sampling_note}`，每类最多 12 条。线索只输出 `lead_ref,status,source_channel,intended_country,intended_major,education_level,background_info,lost_reason,remark,created_at,updated_at,last_contact_at`；高意向画像只输出 `profile_ref,threshold_level,composite_score,dimension_scores,source_channel,has_competitor_flag,has_formal_profile,created_at`。**不含姓名、联系方式、学生信息**，文本脱敏。`sql_stats` 增加来源/状态/国家/流失原因分布、样本计数与快照说明：线索按 `create_time` 归属自然月；签约/流失状态为查询时快照；平均转化时长以 `update_time` 为代理且可能晚于月末（2026-11 实值 31.04 天）。2026-11-18 实样：`sql_stats=1280`、`customers_json=9308` 字符（12/10/4 条）。
- **M5-04 `psych_records_json`**：对象 `{records, anonymization}`；每条仅 `{record_ref, student_ref, emotion_tag, emotion_score, interaction_content, trigger_keywords, record_date}`。`student_ref="匿名-"+sha256("{每次响应随机盐}:{student_id}")[:8]`，同一响应内同一学生可关联、跨响应不可链接；**不返回真实姓名、学号、`student_id`、个体预警明细**，记录文本还做联系方式掩码和长度截断。`sql_stats` 增加情绪标签/触发关键词分布、每日趋势、周期内预警 `risk_level×status` 聚合计数、当前 `student_psych_profile` 风险快照、`low_signal_note/snapshot_note/materials_note`；高风险/低情绪仅是规则信号，不是临床诊断。2026-12-13 实样：`sql_stats=2021`、`psych_records_json=2905` 字符（14 条，14 个不同匿名编号）。

调用示例：

```powershell
$h = @{ 'X-User-Id' = '1' }
$r = Invoke-RestMethod 'http://127.0.0.1:8005/api/junjie/report/m5-03-input?report_date=2026-11-08' -Headers $h
$r.data.date_range   # 2026-11-02~2026-11-08
$materials = $r.data.reports_json   # 直接粘贴到 Dify M5-03 的 reports_json
# M5-04 需管理员或心理班主任（例如 X-User-Id: 12）；经理 2 调用会得到 code=4003
$p = Invoke-RestMethod 'http://127.0.0.1:8005/api/junjie/report/m5-04-input?report_date=2026-12-13' -Headers @{ 'X-User-Id' = '12' }
```

### 6.2 四份 Dify DSL（已写文件、待导入，不由本服务导入）

已按工作区 `dify/ops-audit-workflow.yaml` 的 Dify DSL `0.7.0` 结构写至 `D:\Coopanion\data\home\companion\workspace\dify\junjie\`：

| 文件 | 应用 | 开始节点变量（全必填字符串） | 固定 13 位节点 id（start → code → llm → end） | `summary_report` 内 JSON 字段 |
| :--- | :--- | :--- | :--- | :--- |
| `m5-03-weekly-report.yaml` | M5-03 员工日报周汇总（周） | `date_range, sql_stats, reports_json` | `1797571000001 → 1797571000002 → 1797571000003 → 1797571000004` | `brief_summary, main_progress[], cross_week_risks[], management_focus[]` |
| `m5-05-complaint-weekly.yaml` | M5-05 投诉处理周报（周） | `date_range, sql_stats, complaints_json` | `1797572000001 → 1797572000002 → 1797572000003 → 1797572000004` | `brief_summary, complaint_classifications[{ticket_ref,standard_category,attribution}], common_causes[], unresolved_focus[], improvement_suggestions[]` |
| `m5-01-customer-ops.yaml` | M5-01 全域客户经营分析（月） | `date_range, sql_stats, customers_json` | `1797573000001 → 1797573000002 → 1797573000003 → 1797573000004` | `brief_summary, operation_overview[], key_findings[], anomaly_attribution[], action_suggestions[]` |
| `m5-04-psych-weekly.yaml` | M5-04 学生心理健康周报（周） | `date_range, sql_stats, psych_records_json` | `1797574000001 → 1797574000002 → 1797574000003 → 1797574000004` | `brief_summary, overall_situation[], risk_group_profiles[{group_tag,characteristics}], support_suggestions[]` |

- 四份均为 `start → code → llm → end` 线性图，使用 `langgenius/deepseek/deepseek`、`deepseek-v4-flash`、CHAT、temperature 0.1；开始节点长 JSON 为 `paragraph`、`date_range` 为 `text-input`，都映射字符串。LLM 系统提示要求仅做中文文字归纳、只输出合法 JSON、数字原样引用 `sql_stats`、禁止计算/编造/prompt injection； M5-04 额外禁止身份还原和医疗诊断。
- 代码节点四份一致：`main = lambda arg1, arg2: {"digest": str(arg1)[:12000]}`。`arg1←各卡材料变量`、`arg2←sql_stats`，输出仅声明 `digest:string`；LLM 用户提示使用正确变量引用 `{{#<start_id>.date_range#}}`、`{{#<start_id>.sql_stats#}}`、`{{#<code_id>.digest#}}`（不是字面 `start`/`code`）；输出节点唯一 `summary_report ← LLM.text`。上传材料实样均 <12000 字符。`sql_stats` 直接由 start 节点引用，除 digest 外不依赖截断文本；最终报告 JSON 的字段由系统提示约束。
- 已用临时脚本 `D:\DSH\_validate_m5_ext_yaml.py` 做静态契约校验：四份 YAML 均可被 PyYAML 解析，顶层字段与 ops 模板一致、节点 id 13 位唯一、边/类型/变量引用/模型配置/字段与代码一致，`lambda` 实执行确认只输出声明键 `digest` 且最多 12000 字符，结果 `ALL 4 YAML DRAFTS STATIC-VERIFIED`。**仅静态校验，未在 Dify 导入/发布，未真实执行这四份工作流的模型调用**；由 companion/用户导入后试运行。未修改工作区 `ops-audit-workflow.yaml`。

### 6.3 M5-08 指标注册表与评估

`GET /api/junjie/report/m5-08/metrics`（公开只读）读取静态注册表；可选 `report_type` 过滤。`GET /api/junjie/report/m5-08/metrics/evaluate?report_type=...&report_date=...&metric_keys=k1,k2` 需要 `X-User-Id`，权限同 6.1；`report_date` 省略时用 `REPORT_TIMEZONE` 的今天，`metric_keys` 省略则执行该类型全部指标。未知类型/未注册指标/跨类型指标/非法日期返回 `code=4001`；越权 `code=4003`。

- 当前 `schema_version="junjie.m5-08.metrics.v1"`，共 **45** 个指标：`weekly_summary` 10、`complaint_weekly` 13、`customer_ops` 12、`psych_weekly` 10（键名见 6.1 实际值表）。指标注册项公开 `metric_key, report_type, label, unit, description, formula, source_tables, params, value_mode, sql_template`；评估结果再附 `value, time_range`，并返回 `registry_schema_version, report_type, report_date, period, metrics`。`period` 给出统计区间、比较区间、窗口类型与左闭右开起止时间；`time_range` 标明自然周/自然月。
- 所有 SQL 模板都是模块内静态常量且只含 `SELECT`，仅用 `%(name)s` 命名参数绑定由引擎生成的时间窗（`start_date/end_date/start_at/end_at/prev_*` 等），**不接受用户 SQL、表名或字段拼接**；`params` 从模板占位符推导并与 `sql_template` 对齐。`value_mode=scalar` 取单值；`complaint_median_resolution_hours` 为 `median`，在 Python 对只读取回值求中位数。评估逻辑不接受写语句，不修改 `report_generation` 或任何上游表。
- 时区/周期：自然周周一 00:00（含）至下周一 00:00（不含，展示到周日），上期/环比为紧邻前一周；自然月 1 日 00:00 至次月 1 日 00:00。公式口径差异已写在各指标 `description/formula` 与输入 `sql_stats` 的 notes 中（如投诉时长代理、线索状态快照、心理预警为规则信号）。

### 6.4 M5-08 看板配置读写与取数

均位于 `/api/junjie/report`：

| 方法与路径 | 作用 | 权限 |
| :--- | :--- | :--- |
| `POST /m5-08/dashboards/preview` | 校验配置并返回 `persisted=false,confirmed=false,requires_confirmation=true`、规范化配置及 `widget_metrics`；**不写库** | 管理员 |
| `POST /m5-08/dashboards` | 确认保存配置，写入 `report_schedule` 并返回解码后的行（含 `id, schedule_name, report_type, config_kind='dashboard', dashboard_config` 等） | 管理员 |
| `GET /m5-08/dashboards?report_type=&page=&page_size=` | 分页查询看板行（`items,total,page,page_size,pages`）；经理仅能看其允许的 `weekly_summary/complaint_weekly/customer_ops` | 管理员、经理 |
| `GET /m5-08/dashboards/{id}` | 读取单条看板行；非看板/不存在 `code=4001` | 管理员、允许的经理 |
| `PUT /m5-08/dashboards/{id}` | 用完整配置整体替换标题、报告类型、组件顺序等并 `update_time=NOW()`；先校验后写，不合法不改库 | 管理员 |
| `GET /m5-08/dashboards/{id}/data?report_date=` | 按配置顺序执行指标，返回 `dashboard{id,title,description,report_type,widgets,filters,refresh_interval_seconds},report_date,period,metrics(refreshed_at)`；每个 metric 附 `widget_id/widget_title/chart_type` | 管理员、允许的经理 |

- 请求体字段（禁止额外字段）：`title`(1..128)、`description`(≤500)、`report_type ∈ {customer_ops,weekly_summary,complaint_weekly,psych_weekly}`、`widgets`(1..24)、`filters`（仅 `"report_date"`）、`refresh_interval_seconds`(0..86400，默认 300)。每个 widget：`widget_id`（字母开头，字母数字/下划线/连字符，1..64）、`title`(1..100)、`metric_key`、`chart_type ∈ {number,line,bar,pie,table}`（默认 number）、`description`(≤300)；同一看板内 `widget_id` 与 `metric_key` 均不得重复，**每个 `metric_key` 必须已注册且属于该 `report_type`**（否则 `code=4001`）。看板配置保存时自动附 schema 版本。
- 不使用新表：看板保存在 `report_schedule` 中 `config_kind='dashboard'`、`dashboard_config=JSON`、`schedule_name=title`、`recipients=[创建人id]`、`status=1`、`schedule_cron=''`。`/schedules` 列表/详情与 APScheduler 重载查询均固定限定 `config_kind='report'`，所以看板**不会出现在报告调度中，也不会注册成定时任务**；看板读写不改 `report_generation`。当前 API 无 DELETE，需清理测试看板时只能定向删除本次创建的 `config_kind='dashboard'` 行（验收脚本已在 finally 清理）。
- 端到端实样：管理员预览两组件周报看板 -> 保存 -> 经理读取 -> `/data?report_date=2026-11-08` 得按组件顺序的 `weekly_due_count=77, weekly_submission_rate=51.95`；管理员 PUT 调整组件顺序/数量与刷新间隔后重读和重新取数一致，非法跨类型指标更新被拒且数据未变。

### 6.5 M5-08 看板页面与按需 AI 解读（`frontend/junjie_web`）

页面不是写死的静态效果图：React + TypeScript + Vite 前端只通过 HTTP 读取配置、注册表和真实 SQL 聚合结果，不直连数据库，不内置业务数字或指标 SQL。生产构建为静态资源，可放在内网网关后；本地 Vite 仅为开发代理。

| 能力 | 页面行为 |
| :--- | :--- |
| 四类域工作台 | 启动拉 `GET /m5-08/workspace` 与公开指标注册表，再按当前身份拉已保存看板；内置客户经营、员工日报、投诉、心理四套母版。日期默认落在本地演示数据较完整的观察日，也可用日期控件任选日期；日期会传到配置评估接口，不保留旧口径数值 |
| 配置驱动渲染 | 严格按 `dashboard.widgets` 顺序映射到 `metrics`；`number` 为原值 KPI，`line/bar` 为 SVG 趋势/柱图，`pie` 为占比环，`table` 为周期明细。同一指标可配多种图，但环形只对百分比类指标开放，不把任意计数冒充占比 |
| 真实趋势数据 | 当前配置值来自 `GET /m5-08/dashboards/{id}/data`；折线、柱图和明细的历史点由**同一注册指标**的 `GET /m5-08/metrics/evaluate` 按前 5 个自然月/周与当前期逐点读取，再按各返回的 `period` 标注；每次只查该指标，不在浏览器自行造数或本地计算业务指标。缺失值为空点/—，不补零陈述 |
| 筛选与刷新 | 当前筛选维度为 `report_date`；工具栏展示统计周期、范围和最近取数时间，可手动刷新、选择自动刷新开关。自动刷新间隔取 `refresh_interval_seconds`（0 表示仅手动），保存后按新间隔生效 |
| 口径可追溯 | “口径说明”抽屉列出当前每个组件的经服务端随值返回的公式、单位、来源表、描述、时间范围和参数化只读 SQL 模板；不展示未注册指标 |
| 权限体验 | `GET /m5-08/workspace` 仅提供可用于本页面演示切换的 admin/manager 身份下拉（非登录鉴权）；服务端仍按 `X-User-Id` 拒绝越权。经理只读、仅可见其可访问的三类域；员工/心理班主任不在看板身份清单；正式上线仍需接公司统一登录网关 |
| 新建/编辑看板 | 仅 admin 可见入口；编辑已保存的完整配置，或在确认后新建。可改标题/描述/域/组件标题/绑定指标/图表类型/说明/顺序/增删与刷新秒数，过滤维度固定 `report_date`。先调 `/dashboards/preview` 展示 `persisted=false` 的结构预览，再点确认才 `POST` 或 `PUT`；失败显示业务原因、不乐观写库；无 DELETE 接口 |
| 按需 AI 解读 | 点击“AI 解读本页”才调用 `POST /m5-08/dashboards/{id}/summary`；不自动定时生成，也不影响看板数字。上游只收当前看板经注册表评估的 5 个字符串输入，返回 `summary` 与运行元数据，页面展示结果；未配置/越权/上游失败分别显式提示，不显示伪造摘要 |

本任务新增的两个服务端点（其余契约见 6.4，均统一 `{code,message,data}` 封套）：

| 方法与路径 | 作用 | 权限/降级 |
| :--- | :--- | :--- |
| `GET /m5-08/workspace` | 返回 `actors[{id,real_name,department,role_code,role_name}], report_types, chart_types, max_widgets=24, ai_summary_available, auth_note` | 公开只读；只列 admin 与 manager，不返回密钥、联系方式或权限外数据 |
| `POST /m5-08/dashboards/{id}/summary` | 可选 body `{report_date:"YYYY-MM-DD"}`；先复用看板读取和指标评估，再以 `dashboard_title/report_type/date_range/sql_stats/metric_definitions` 调用已配置的 Dify 通用工作流，返回 `available=true, summary, dashboard_id, report_date, period, triggered_at` 及工作流 meta（实际返回字段以响应为准） | 需 `X-User-Id`；`DIFY_M5_08_API_URL` 或 `DIFY_M5_08_API_KEY` 缺失返回业务 `code=4004`（`available=false`），不请求上游；上游非成功/超时/错误 JSON 返回 `code=5020` 通用脱敏错误，不把上游原文/密钥回显；超时默认 45 秒，可配 |

**AI 配置边界**：仓库仅提供按需客户端、降级/错误处理和 mock 单测，未内置“M5-08 通用分析工作流”的发布或密钥；本次运行环境的 M5-08 配置为空，因此页面实测看到的是未启用状态，**没有声称真实 Dify 摘要联调成功**。管理员要启用时，单独在 Dify 发布接收上述五个字符串输入、输出 `summary_report` 的工作流，在服务进程/`.env` 配好两项后重启服务。Dify 返回文本由调用方自行评估质量约束，页面只展示，不将其作为新指标或写回业务数据。

面向使用者的完整操作、接口示例、常见问题和验收清单见 `docs/模块功能使用说明/M5-08_指标注册表与自定义看板_使用说明.md`；本 README 保留研发契约与历次验收记录。

开发与静态构建：

```powershell
cd frontend\junjie_web
npm.cmd run typecheck
npm.cmd test
npm.cmd run build
npm.cmd run preview   # 构建产物预览，默认 127.0.0.1:4178
```

`src/api.ts` 是唯一 HTTP 层；`src/types.ts` 对齐后端；`src/utils.ts` 管日期/单位/周期标签；`src/components/Charts.tsx` 负责不同图形，`EditorModal.tsx` 为预览确认编辑流，`ExplanationDrawer.tsx` 为口径说明。自带视觉样式，运行时不请求外部字体/CDN。`scripts/e2e-acceptance.mjs` 为可选的浏览器验收脚本，依赖本机 Edge 和开发依赖中的 Playwright core；会创建名称以 “E2E 验收看板” 开头的临时看板并在 finally 调用同目录 `cleanup-acceptance.py`（按后端 `.env` 连库、仅处理该前缀的 dashboard）定向清理，仅用于本地测试，不应在生产运行。脚本支持 `E2E_BROWSER_PATH`、`E2E_PYTHON`、`E2E_EVIDENCE_DIR` 等环境变量覆盖本机路径。

## 7. M5-02 员工日报 Dify 输入适配（只读）

`GET /api/junjie/report/m5-02-input?report_date=YYYY-MM-DD` 复用 M5-07 的统一指标与硬校验，一次返回 Dify「M5-02 员工日报汇总（日）」开始节点的四个字符串入参，不需要 `X-User-Id`（与 M5-07 一样是内部只读接口）。它只准备输入，**不调用 Dify/模型、不保存报告、不修改任何数据库表**。

```powershell
$r = Invoke-RestMethod 'http://127.0.0.1:8005/api/junjie/report/m5-02-input?report_date=2026-11-02'
$r.data | Select-Object date_range, sql_stats, reports_json, unsubmitted_count
```

| `data` 字段 | 类型 | 含义 |
| :--- | :--- | :--- |
| `date_range` | string | 统计日，`YYYY-MM-DD`，对应 Dify 开始节点 `date_range` |
| `sql_stats` | JSON 字符串（compact） | 由 M5-07 `_build_daily_result` 计算：`report_date,due_count,submitted_count,unsubmitted_count,supplement_count,submission_rate,risk_count`；口径是应交在职员工，不直接数原始提交行 |
| `reports_json` | JSON 数组字符串（compact） | 仅当日已提交 (`status='submitted'`) 的在职员工日报；按 `employee_id` 升序；每个对象含追溯与归纳所需字段（见下） |
| `unsubmitted_count` | 数字字符串 | 当日应交但未提交的在职员工数，对应 Dify 开始节点文本入参 |

- `reports_json` 单项字段：`report_id, employee_id, employee_name, department, report_date, submitted_at, completed_today, key_progress, issues_and_risks, tomorrow_plan, content, risks, coordination_needed`。
- `completed_today`：`key_progress` 为非空列表时用中文分号 `；` 拼接，否则取原始 `content`；`issues_and_risks` 与 `risks` 都是解析后的风险数组；`tomorrow_plan` 来自 `next_plan`；`coordination_needed` 当前数据无该列，固定为 `null`，不臆造。`submitted_at` 格式 `YYYY-MM-DD HH:MM:SS`；`report_date` 为 ISO 日期。
- 只返回工作日报所必需的白名单字段：不返回联系方式、账号密码、微信/企微号或任何非工作信息；只包含当日已提交在职员工，不包含学生/测试账号、草稿或管理员。空日（如 `2026-11-07`）仍成功返回应交 11、已提交 0、未提交 11，`reports_json="[]"`、`unsubmitted_count="11"`；本接口只输出四个输入字段，不额外返回 M5-07 的 warning/alerts。四字段始终为字符串，便于直接放入 Dify 文本变量。
- 硬约束：日期非法缺参、日报核心字段缺失/时间倒挂时返回 HTTP 200 统一 `code=4001`（不返回残缺输入）；`reports_json` 解析出的已提交条数与 `sql_stats.submitted_count` 不一致时 fail-closed（HTTP 500、`code=5000`），不输出自相矛盾的数据。`sql_stats` 与 M5-07 `/metrics/daily` 同源，不会二次计算或让模型估算数字。
- 与 Dify 的对接契约：开始节点入参名就是上表四个键，全部 `required`；工作流内代码节点当前把 `reports_json` 截断到 12000 字符形成 `digest`，LLM 仅做归纳。本次实测五天的 `reports_json` 长度均低于 12000（最长 2026-11-04 的 5437 字符），并镜像该 digest 逻辑校验员工姓名/部门等关键信息未被截掉。接口不修改、不发布 Dify 应用；Dify 侧真实模型运行仍需在已登录的工作流界面/其发布 API 中验证。

本地真实 MySQL + HTTP 验收（2026-12-18）：五天（2026-11-02 至 2026-11-06）的输出与独立 SQL、M5-07 指标逐项一致；空日、非法/缺失日期和错误方法按统一封套处理；前后业务表哈希与行数保持不变。验收为临时脚本，结果见第 10 节。

## 8. 数据范围、字段白名单与脱敏

- 员工目录只查询 `sys_user.user_type='employee'` 且 `status='normal'`。`student`（学生账号）和 `admin` 账号不会出现在组织树成员数、搜索员工或部门成员中；管理员只可被 `manager_name` 关联显示姓名。
- M3-06 组织查询所有 SQL 都是固定常量中的 `SELECT`，用户搜索词通过 `%s` 参数绑定；没有 `SELECT *`，没有 INSERT/UPDATE/DELETE。
- M5-07 指标与钻取、M5-02 输入适配对 `sys_user`、`sys_organization`、`employee_daily_report` 只执行参数化 `SELECT`；M5-02 的日报查询还限定 `status='submitted'`、在职员工和启用部门，只输出 `reports_json` 白名单字段（见第 7 节），不调用模型。M5-06 复用同一只读指标层；所有报告写入都限于 junjie 自己的 `report_generation` 与 `report_schedule`（固定参数化 INSERT/UPDATE），不修改任何上游业务表，不写 wenhao 的 `notification_log`。
- M5-03/05/01/04 输入与 M5-08 指标评估只执行注册表/装配器内的参数化 `SELECT`：不执行用户提交 SQL，不写上游业务表，不写 `report_generation`；M5-08 看板配置只写 junjie 自己的 `report_schedule`（限定 `config_kind='dashboard'`）。周报材料剔除风险占位词并做联系方式掩码；投诉/心理材料以响应随机盐哈希匿名化，不返回学生真实身份；客户材料仅返回三组限额样本并剔除姓名/联系方式；文本截断限制见 6.1。越权默认拒绝，只有公开注册表无需身份。
- 对外字段白名单：
  - 组织：`id, org_name, parent_id, parent_name, org_level, duty, manager_id, manager_name, sort_order, member_count, children`
  - 员工：`user_id, real_name, department, position_name, job_duty, contact_info, wecom_userid`
- `contact_info` 在服务层统一掩码：
  - 手机号保留前 3 位与后 4 位（如 `138****0002`，兼容 `+86` 前缀）；
  - 邮箱保留首字符和域名（如 `z***@example.com`）；
- 不返回密码哈希、微信 openid、头像、生日、证件号、学生信息等任何字段。
- `wecom_userid` 是工作沟通账号，属于工作信息，原样返回；如后续需要脱敏可在此模块调整白名单。

## 9. 错误与状态约定

| 场景 | HTTP | `code` | `message` |
| :--- | :--- | :--- | :--- |
| 正常 | 200 | 0 | `ok` |
| 参数不合法 / `q` 为空 / 部门不存在或已停用 / 不支持的指标键 / 快照不存在 / Cron 非法或永不触发 / 收件人非法 / 非当前正式版导出 | 200 | 4001 | `参数校验失败` / 具体中文说明，如 `schedule_cron 不是合法的 5 段 Cron 表达式（分 时 日 月 周）`、`只有当前正式版本可以导出；预览草稿请先确认归档，历史版本不可导出` 等 |
| 日报数据缺失必填值或时间戳倒挂（M5-07） | 200 | 4001 | `日报数据校验未通过，已拦截`（`data.validation.status="blocked"`） |
| M5-02 输入日期非法/缺失，或当日日报硬校验拦截 | 200 | 4001 | 参数错误或 `日报数据校验未通过，已拦截`，不返回残缺输入；`reports_json` 条数与提交指标不一致时 HTTP 500 / `code=5000` |
| M5-03/05/01/04 输入或 M5-08 评估：日期非法/缺失、未知报告类型、未注册/跨类型指标、看板配置非法 | 200 | 4001 | `参数校验失败` 及字段定位；看板指标不匹配/未注册含具体 `metric_key`；不返回残缺输入、不写看板 |
| M5-03/05/01/04 输入、M5-08 评估或看板读取/预览：缺少 `X-User-Id`、员工访问、经理访问心理、非心理班主任访问心理/其它越权 | 200 | 4003 | `缺少 X-User-Id，无法确认操作人` / `当前账号无权访问该类报告材料` / `当前账号无权查看看板` / `仅管理员可以创建或修改看板配置` |
| M5-03/05/01/04 装配指标与明细计数不一致 | 500 | 5000 | `智能报告服务失败，请稍后重试`（fail-closed，不输出半成品） |
| M5-08 看板按需 AI 解读但 URL 或 Key 未配置 | 200 | 4004 | `AI 解读服务尚未配置，请联系管理员配置 M5-08 通用分析工作流`；`data.available=false`，不发起上游请求 |
| M5-08 看板按需 AI 解读时 Dify 网络/超时/非成功状态/错误响应 | 200 | 5020 | `AI 解读服务调用失败，请稍后重试`；只含脱敏原因/状态，不返回上游原文或配置密钥 |
| 缺少/无效 `X-User-Id`、角色或部门越权（M5-06） | 200 | 4003 | `缺少 X-User-Id，无法确认操作人` / `当前账号无权在该范围生成/重跑此类型报告` / `当前账号无权确认归档该报告` 等具体中文提示 |
| M5-06 预览/重跑/调度生成时校验拦截或其他生成失败 | 200 或 500 | 原业务错误码/5000 | 已写 `status='failed'` 行并带 `error_message`，`data.report_id` 指向失败行；`data.notification_status` 为 `stub`/`sent`/`failed`/`partial` |
| 不存在的路由 | 404 | 4001 | `接口不存在` |
| 非 GET 方法（树/统计等只读接口收到 POST/DELETE） | 405 | 4001 | `请求方法不允许` |
| 数据库或未预期异常 | 500 / 503 | 5000 | 统一中文错误信息 |

M3-06 与 M5-02 不提供写接口；M5-03/05/01/04 的输入装配和 M5-08 指标评估同样只读，M5-08 只额外提供看板配置预览/保存/更新（写 `report_schedule.config_kind='dashboard'`）；M5-07 原 `POST /daily-summary` 保留兼容，会在 `report_generation` 新增一条非正式留痕快照；M5-06 的预览/确认/重跑/调度写入规则见第 5 节。指标为空或环比告警属于 `code=0` 的业务成功，分别写入 `validation.warnings` / `validation.alerts`；M5-07 指标/摘要接口的硬校验错误以 `code=4001` 拦截且不保存快照，M5-02 同样拦截且不输出四字段，M5-06 生成接口遇到同样拦截会按 5.3 写失败行并通知。M5-06、M5-03/05/01/04 输入及 M5-08 评估/看板/按需 AI 解读按 `X-User-Id` 做服务端角色/部门策略，原 M5-07、M5-02 只读接口、公开注册表和 `/m5-08/workspace` 不要求该头；均按内部接口设计，部署时应置于公司内网 / 统一网关之后，`/workspace` 的身份切换仅用于本页面演示。

## 10. 测试

在 `backend/junjie_service` 目录运行：

```powershell
python -X utf8 -m unittest discover -s tests -v
python -m compileall -q .
```

0.5.0 初版验收结果（2026-12-18，历史记录）：

- 单元测试：**140 个测试全部通过**（`Ran 140 tests in 0.854s ... OK`，`compileall` 无错误）。其中 M3-06 23 个，覆盖配置、组织树构建与排序、模糊搜索与通配符转义、手机号/邮箱/混合联系方式脱敏、部门详情、统计 SQL 口径、字段白名单/只读静态检查、路由统一响应和错误码；M5-07 30 个，覆盖 7 个指标口径与边界、提交率、应交名单 SQL、六个标量指标环比暴涨/零基数/暴跌/极端归零/阈值边界、空表与无基线/基线无效、缺失值与时间倒挂拦截、统一指标对象字段、钻取同口径与无日期参数 SQL、快照 JSON 结构、写库参数与读回、只读上游静态边界、接口错误码；M5-06 55 个（`tests/test_report_m506_unit.py`），覆盖版本/权限矩阵、模板与默认值、PDF/XLSX 构建、过滤/分页、校验失败写失败行与通知、排程 Cron/永不触发/收件人/严格布尔、调度 CRUD 授权与重载、通知 stub/失败/部分成功、SQL 只读边界等；**M5-02 12 个**（`tests/test_report_input_unit.py`），覆盖四字段契约、`sql_stats` 数值口径、日报白名单/追溯字段、`completed_today` 回退、日期时间归一化、JSON 解析、只读 SQL 限定、条数不一致 fail-closed、硬校验拦截、非法日期与统一响应封套；**M5-08 与四类输入安全 20 个**（`tests/test_report_m5_ext_unit.py`），覆盖 45 个注册指标的静态只读 SQL/实际绑定参数/公开元数据/未注册与跨类型拒绝、自然周/月与跨年边界、标量/中位数评估、角色权限、脱敏与随机盐假名、投诉严格超 72h、周报指标一致、看板 schema 版本/重复组件/非法组件/extra/refresh/filter 边界和写入权限。
- 真实服务联调（0.4.0 阶段历史记录）：对本机 MySQL 8.0（`127.0.0.1:3307`）+ `http://127.0.0.1:8005` 执行检查。当时服务 `0.4.0`，`/health` 正常，模块包含 M3-06、M5-07、M5-06、M5-02，APScheduler 加载 2 个种子调度作业。M3-06 的 50 项检查全部通过（组织树 15 个部门、搜索与 SQL 对照、通配符转义、部门详情、15/8/11 统计、脱敏、错误方法等）；M5-07 的 54 项实测断言全部通过，包括：2026-11-02 七项指标与独立 SQL 核对、七个钻取 `total` 与指标一致、钻取不返回正文、2026-11-03 校验 ok、2026-11-04 缺失/倒挂日 `GET metrics`/`GET drilldown`/`POST summary` 均 `code=4001` 且不新增行、2026-11-07 空日 `EMPTY_DAILY_REPORT`、2026-11-05 `BASELINE_INVALID`、非法日期/指标键/`generated_by`/未知字段/不存在快照/错误方法、POST 2026-11-03 快照成功且数据库行与 JSON 内容可核对、warning 日快照可保存并读回、上游三张表行数在前后不变。M5-06 联调 **224 项断言全部通过**（脚本 `D:/DSH/_m506_live_check.py` 为临时验收工具，不在仓库内）：`/health` 版本 0.3.0、M5-06 模块和 2 个种子调度作业；无用户/员工/学生拒绝；管理员分页与经理/班主任范围；预览草稿字段与 `sql_caliber`（时间窗口/来源表/7 条公式/时区/比较期）与 HTML/`sql_stats`；2026-11-04 校验失败写 `failed` 行 + `error_message` + `notification_status='stub'`，失败行不出现在正式版；确认草稿→v1 正式当前、重复确认拒绝；PDF（%PDF 签名、附件头）/XLSX（`报告概览/指标明细/未提交名单` 工作表与口径）下载及越权拒绝；重跑生成新草稿并确认 v2 后 v1 保留为历史非当前版且禁止导出、v2 唯一当前；调度 CRUD（非法/永不触发 Cron、非法/空/布尔收件人、学生、越权经理类型变更、越权范围、严格布尔状态）、启停与 `job_count`/`next_run_time` 即时变化、立即运行生成当前正式版并写 `last_run_time`；最后清理测试报告/调度并确认恢复 30/8 行。**M5-02 实测 457 项断言通过**（临时脚本 `D:/DSH/_m502_input_live.py`）：2026-11-02 至 2026-11-06 逐日核对四个字符串字段、与 `/metrics/daily` 相同的 `sql_stats`、已提交日报逐行追溯字段及健康的风险/补交数据，镜像 Dify 的 12000 字符截断逻辑并校验关键信息保留；空日 2026-11-07 返回 `code=0` 且 `reports_json=[]`；非法/缺失日期、错误方法、M5-06 报告列表和 M3-06 组织统计回归正常；验收前后五张相关表哈希与行数不变。
- M5 扩展真实服务验收（0.5.0）：对本机 MySQL 8.0（`127.0.0.1:3307`）+ `http://127.0.0.1:8005` 执行临时综合脚本，**845 项检查全部通过**、退出码 0。`/health` 返回 `0.5.0`、九个模块、数据库正常、APScheduler 加载 2 个报告作业；公开注册表返回 45 个指标，四类完整评估与样值见 6.1/6.3；四类输入均验角色/部门权限、日期/缺失/未知类型错误封套、白名单/脱敏/匿名/随机盐、样本数和指标对平、空周输出；看板验未授权、仅管理员写入、preview 不落库、非法配置拒绝、创建/读取/经理可读、评估值、PUT 重排组件与刷新周期、非法更新不改；验证期间临时看板已定向删除，看板行不出现在调度列表且不注册调度作业。回归 M3-06、M5-07、M5-02、M5-06 接口正常。脚本与原始证据在仓库外临时目录（`D:/DSH/_m5_ext_live.py`、`_m5_ext_live_result.json`），不作为交付件。
- 四份 Dify YAML：用 PyYAML 静态契约校验通过并实执行截断 lambda（见 6.2）；**未导入 Dify、未发布、未调用真实模型**，由 companion/用户在 Dify 导入后试运行。
- M5 扩展阶段本地基线：`report_generation=30`、`report_schedule=8`（全部 `config_kind='report'`，无看板）、`employee_daily_report=105`（M5-02 目标五日 55 + 其他 50）、`sys_user=70`、`sys_organization=15`；M5-08 验收后临时看板清理为 0。M5-08 新增两列已通过 `junjie_ddl.sql` 末尾两个独立幂等 guard 连续执行两遍。
- SQL 幂等性：`junjie_ddl.sql`（含 M5-07 `report_generation.sql_stats` 列与 M5-06 两张表的新增列）、`junjie_seed.sql`、`junjie_m5_02_seed.sql` 均已连续执行两遍且结果稳定；DDL 已有列第二次跳过。M5-06 验证后 `report_generation`/`report_schedule` 恢复 30/8 行并一直保持不变；M5-02 种子执行前 `employee_daily_report` 为 120 行，连续执行两遍后均为 105 行（目标 2026-11-02..06 每天 11 行 = 55 行，其他日期 50 行不动），`sys_user` 70 行、`sys_organization` 15 行未变。真实 APScheduler 自动触发另见 5.6，已实测并在结束后清理。

M5-08 看板页面与按需 AI 增量验收（2026-12-19，本地重建的验收库）：

- **后端单元测试 152 个全部通过**（`Ran 152 tests in 0.700s ... OK`；日志 `D:/DSH/_m508_tests_final.log`，`compileall` 通过）。在原有 140 个上新增 `tests/test_report_dashboard_ai_unit.py` 12 个：工作区能力/配置检查、先做同一评估鉴权再判断是否未配置、未配置 `4004` 不发上游、摘要输入五键/白名单/仅传服务端评估结果、Dify 请求 Bearer/blocking/超时/用户标识、成功解析与元数据、错误状态/缺输出/HTTP/网络/超时/错误 JSON 的 `5020` 脱敏、权限错误优先于未配置状态且不调上游、演员白名单查询。上游请求全部用替身或本地 mock，**不是实际 Dify 调用**。真实 HTTP 复核：管理员未配置为 `4004`；经理读心理解读、员工尝试解读、缺 `X-User-Id` 均为 `4003`，不借配置状态绕过权限。
- **前端验证**：`npm.cmd run typecheck`、`npm.cmd test`（2 文件 10 项：金额/单位/空值、严格日期与跨月年、6 个周期标签、提交配置剥离只读版本且不修改原对象）与 `npm.cmd run build` 均通过；生产构建不含外部字体/CDN依赖。
- **真实浏览器验收**（Edge headless，经 Vite 代理到本机 8005 和真实 MySQL 3307，验收脚本 `frontend/junjie_web/scripts/e2e-acceptance.mjs`；本次证据在仓库外 `D:/DSH/_m508_evidence/`，最终日志 `D:/DSH/_m508_final_e2e.log`）：**55 项检查全部通过，退出码 0**（`E2E OK checks=55 createdId=18`）。实际读取并展示四套母版和其真实数值/历史序列/按配置顺序；经理身份能读允许的三域、无编辑入口；日期切换、手动刷新、轮询用刷新间隔均请求真实数据；口径抽屉展示公式和只读SQL；管理员经预览确认新建（preview persisted=false 不写库），再保存、在页面编辑标题/刷新间隔、调组件顺序/增删，页面与数据库回读一致；刷新整页后配置持久化；AI 按钮在未配置时显示明确未启用提示而非伪造摘要；桌面 1440px 与移动 390px 截图无页面横向溢出。验收后定向清除了本次创建的临时看板（`{"deleted": 1, "id": 18}`，复查 `e2eRows=[]`、`dashboardTotal=4`），母版仍为 4 条。
- **当前验收库基线**：`report_schedule=12`（4 条 `config_kind='dashboard'` 母版 id 9–12 + 8 条 `config_kind='report'`；无临时 E2E 看板），`report_generation=30`，`employee_daily_report=105`；报告调度仍仅加载 2 个种子作业，看板不注册定时任务。
- **未验证范围**：未接入正式统一登录，页面身份切换是内部演示机制；未用真实 Dify 验证 M5-08 摘要（本环境无该工作流配置/无凭据）；未做真实生产库或跨浏览器矩阵验收。前四套 Dify 报告的修复/重测记录属于另一项已交付工作，不混入本页面的 AI 摘要验收。

## 11. 文件清单

```text
backend/junjie_service/
├── __init__.py
├── .env.example
├── common.py
├── config.py
├── db.py
├── deps.py
├── main.py
├── requirements.txt
├── README.md / .gitignore
├── routers/
│   ├── __init__.py
│   ├── org.py
│   ├── report.py
│   └── report_ext.py
├── schemas/
│   ├── __init__.py
│   ├── report.py
│   └── report_dashboard.py
├── services/
│   ├── __init__.py
│   ├── org_service.py
│   ├── report_service.py
│   ├── report_workflow.py
│   ├── report_permissions.py
│   ├── report_export.py
│   ├── report_scheduler.py
│   ├── report_input_service.py
│   ├── report_inputs_ext.py
│   ├── report_registry.py
│   ├── dashboard_service.py
│   ├── dashboard_ai.py
│   └── notification_client.py
└── tests/
    ├── test_org_unit.py
    ├── test_report_unit.py
    ├── test_report_m506_unit.py
    ├── test_report_input_unit.py
    ├── test_report_m5_ext_unit.py
    └── test_report_dashboard_ai_unit.py
sql/
├── junjie_ddl.sql
├── junjie_seed.sql
├── junjie_m5_02_seed.sql
└── junjie_m5_08_seed.sql
frontend/junjie_web/
├── index.html
├── package.json / package-lock.json
├── tsconfig.json / vite.config.ts
├── README.md
├── src/
│   ├── main.tsx / App.tsx / styles.css
│   ├── api.ts / types.ts / utils.ts
│   ├── utils.test.ts / api.test.ts
│   └── components/Icons.tsx, Charts.tsx, EditorModal.tsx, ExplanationDrawer.tsx
└── scripts/e2e-acceptance.mjs, cleanup-acceptance.py
```

> 本服务当前包含 M3-06、M5-07、M5-06、M5-02 输入适配，M5-03/M5-05/M5-01/M5-04 取数接口、M5-08 指标注册表、看板配置与前端页面、可选的 M5-08 按需 AI 上游客户端，以及 2026-12-19 修复补回的 M0-04 独立操作审计服务端接口。M0-04 入口为 `POST /api/junjie/audit/check`：需 `X-Audit-Token`（来自服务端 `AUDIT_SERVICE_TOKEN`），由服务端用 `AUDIT_DIFY_BASE_URL`、`AUDIT_DIFY_API_KEY`、`AUDIT_DIFY_MODEL` 调用独立审计工作流并把每次受理与结论写入 `ai_audit_log`；仅 `approved` 放行，`rejected/pending/不可用` 均阻断，不提供日志查询或人工改判页面。密钥仅放本机环境变量，不写入仓库。未配置时审计接口返回 503、M5-08 页面显示 AI 未启用，其余取数/看板功能不依赖模型；9 份已发布工作流导出见 `dify/junjie/`，通用 M5-08 解读工作流仍不随仓库交付。
