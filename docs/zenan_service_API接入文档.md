# zenan_service 对外 API 接入文档

> 版本：v1（2026-12-19） · 服务版本 `0.1.0` · 分支 `feat/zenan`
> 面向：前端、聊天编排层、以及其他需要调用紫南同学服务的同学/服务。
> 本服务内部只有 4 个 Dify 工作流（EX-01/02/04/05）做 LLM 通道，**对外统一通过 `zenan_service` 的 HTTP API 接入，不需要直接调 Dify**。
> 机器可读接口：`GET /openapi.json`；在线调试：`GET /docs`（Swagger UI）或 `/redoc`。

## 0. 快速开始

- 基础地址（联调）：`http://127.0.0.1:8002`
- 业务前缀：`/api/zenan`
- 健康检查：`GET /health`

```powershell
# 仓库根目录启动
python -m uvicorn backend.zenan_service.main:app --host 127.0.0.1 --port 8002
# 健康检查
Invoke-RestMethod http://127.0.0.1:8002/health
```

`/health` 的 `data` 会返回服务版本、`audit_mode`（`mock`/`dify`）、`llm_extract_mode` 和各模块 `enabled` 开关。

---

## 1. 通用约定

### 1.1 统一响应

除文件下载（Excel、模板）外，所有接口返回：

```json
{ "code": 0, "message": "ok", "data": { } }
```

### 1.2 错误码与 HTTP 状态

| code | HTTP | 含义 |
| --- | --- | --- |
| `0` | 200 | 成功（注意：有些「待确认/待人工」也是 code 0，见各接口说明） |
| `4001` | 400 | 参数/校验/格式/状态机/会话错误 |
| `4003` | 200 | 审计驳回（`data.audit_status=rejected` 或 `data.status=rejected`，不写库） |
| `4030` | 403 | 无权限 / 越权 |
| `4040` | 404 | 资源不存在 |
| `4090` | 409 | 冲突（令牌过期/状态漂移/重复/任务运行中/已有 pending 等） |
| `5000` | 500 / 503 | 内部异常或降级（审计不可用返回 HTTP 503 + `data.status=pending_audit`） |

### 1.3 请求格式

- JSON 接口：`Content-Type: application/json`（UTF-8）；文件/语音上传：`multipart/form-data`。
- Excel 导出/模板下载返回二进制，`Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` 或 CSV。
- 时间参数用 ISO 格式（`YYYY-MM-DD` 或 ISO datetime）。
- 分页参数为 `limit` / `offset`（各接口有各自上限与默认值）。

### 1.4 身份与权限（接入必读）

- **当前 zenan 路由还没有接入登录态校验**：服务不解析 `X-Session-Token`（`backend/shared/auth_client.py` 的 `require_context` 尚未挂到本服务路由）。调用方在请求体或查询参数中传 `operator_id`（int）和 `operator_role`（`admin`/`manager`/`team_leader`/`employee`/`student`；多数接口默认 `employee`），由服务内角色规则做权限/可见范围校验。
- 因此**只应部署在可信内网/统一网关后面**；对外公网暴露前必须先补登录鉴权（或在网关侧强制注入并校验身份，禁止客户端自报 `operator_role`）。
- 受角色约束的模块：写操作网关、M3-01/02/03 意向客户、M1-05 复核、M1-08 合规、M1-03 写操作；部分只读接口（如推荐、批量任务）当前没有角色校验，沿用现有路由风格。
- 角色可见范围（M3-02 线索查询 / 写操作）：
  - `admin`、`manager`：全部；
  - `team_leader`：同部门员工名下线索（无部门 → 403/4030）；
  - `employee`：仅本人名下线索，写操作只能改本人线索、新建时只能把 owner 设为自己；
  - `student`：不可查/不可写。

### 1.5 脱敏

- 一个全局响应中间件对所有 `application/json` 响应做脱敏（手机号、邮箱、证件号、微信、QQ 等字段，可用 `ZENAN_PII_EXTRA_FIELDS` 追加字段名）。列表、详情、日志、统计结果默认都是掩码。
- 需要明文只能走 `POST /api/zenan/compliance/reveal`（仅 admin/manager + 必填 purpose + 有效授权 + 写访问日志）。
- **构造写操作预案时必须使用原始明文**，不要用响应里看到的掩码值（`138****5678` 不能当手机号提交）。
- Excel 导出在服务内部单独脱敏（二进制响应不经过 JSON 中间件）。

### 1.6 关键枚举与常量（当前实例）

- 产品线 `product_line`：`新加坡国际本硕升学计划`、`中德精英人才共建计划`（中文全称，必须完全一致）。
- 画像阶段 `stage`：`potential`（潜在）、`formal`（正式）。
- 画像主体 `subject_type`：`potential` / `formal`；合规揭示 `target_type`：`lead` / `potential` / `formal` / `source`。
- 产品匹配 `eligibility` 四态：`matched` / `needs_info` / `not_matched` / `unknown`。
- 写操作 `operator_role` 默认 `employee`；`primary_model` 默认 `qwen-plus`。**`primary_model` 不能等于审计模型**（当前配置 `deepseek-v4-flash`），否则 EX-01 确定性规则直接驳回（`AUDIT_MODEL_SAME_AS_PRIMARY`）。
- 线索状态：`new`（新线索）→ `contacting`（跟进中）→ `qualified`（有意向）→ `signed`（已签约）；任意非终态可 → `lost`（已流失）；`signed`/`lost` 为终态。

---

## 2. 核心：M3-12 写操作安全网关

**所有修改业务表的操作都必须走这套网关**（包括 M1-03/M1-05/M1-06/M1-07/M3-01/M3-03 的写操作），不要绕过。

```
LLM 助手（只能调用 preview，只读）
  → POST /api/zenan/write-ops/preview    生成预案 + 一次性 confirm_token
  → 用户在下一轮消息/确认卡片确认
  → 编排层确认处理器（不是 LLM 工具）调用
    POST /api/zenan/write-ops/confirm    校验令牌/会话/权限/状态机 + EX-01 审计 + 事务写库
  → 判断 code==0 且 data.status=="executed" 才算成功
```

### 2.1 网关接口

前缀 `/api/zenan/write-ops`：

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/catalog` | 列出已注册写操作 Action 及其 `input_schema`（当前 8 个） |
| POST | `/preview` | 生成预案与一次性确认令牌（**不写业务表**） |
| POST | `/confirm` | 用户确认后执行：校验 → EX-01 审计 → 事务写库（幂等） |
| POST | `/cancel` | 取消未执行预案 |
| POST | `/compensate/preview` | 对已执行操作发起补偿预案（仅 admin/manager，窗口内） |
| GET | `/{request_id}` | 查询操作状态与事件流（不返回 `confirm_token`） |

`POST /preview` 请求字段：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `action_id` | string | 是 | 见 `/catalog`，如 `crm.lead.create` |
| `params` | object | 按 Action 要求 | Action 参数（见 2.3） |
| `conversation_id` | string | 是 | 会话 ID |
| `turn_id` | string | 是 | 识别到写意图的那轮消息 ID |
| `operator_id` | int | 是 | 操作人 ID |
| `operator_role` | string | 否 | 默认 `employee` |
| `reason` | string | 否 | 变更/业务原因，高风险管理要求必须填 |
| `user_message` | string | 否 | 用户原话（进日志/审计） |
| `primary_model` | string | 否 | 默认 `qwen-plus`，不得与审计模型相同 |

`POST /confirm` 请求字段：`request_id`、`confirm_token`、`confirm_turn_id`、`conversation_id`、`operator_id`、`operator_role`（默认 employee）、`user_confirmation`（可选，用户确认原话）。

`POST /cancel`：`request_id`、`conversation_id`、`turn_id`、`operator_id`、`operator_role`、`reason`。

`POST /compensate/preview`：`conversation_id`、`turn_id`、`request_id`（被补偿的原操作）、`operator_id`、`operator_role`（须 admin/manager）、`reason`（必填）、`user_message`、`primary_model`。补偿预案生成后仍需再调一次 `/confirm`。

### 2.2 关键状态判断

| 场景 | HTTP | code | data.status | 是否写库 |
| --- | --- | --- | --- | --- |
| 预案生成成功 | 200 | 0 | `pending_confirm` | 否 |
| 确认成功（审计通过并写库） | 200 | 0 | `executed` | **是** |
| 确认幂等重放（已执行） | 200 | 0 | `executed`（`duplicate=true`） | 否（不重复写） |
| 审计转人工/低置信/输出无效 | 200 | 0 | `pending_audit` | 否 |
| 审计驳回（模型/同模型/注入） | 200 | 4003 | `rejected` | 否 |
| 取消成功 | 200 | 0 | `cancelled` | 否 |
| 参数/状态机/会话校验失败 | 400 | 4001 | — | 否 |
| 权限不足/越权 | 403 | 4030 | — | 否 |
| 令牌过期/已用、状态漂移、预案过期 | 409 | 4090 | — | 否 |
| 审计不可用/超时（降级） | 503 | 5000 | `pending_audit` | 否 |

> 放行判定：`code == 0` **且** `data.status == "executed"`。`pending_confirm`、`pending_audit` 都不是成功；`code=4003` 是审计驳回。

`/preview` 返回的 `data` 关键字段：`request_id`、`status`、`operation_kind`（normal/compensate）、`summary`、`changes`（`[{field,label,before,after}]`）、`warnings`、`risk_level`、`action_type`、`requires_reason`、`reversible`、`confirm_token`（只在 preview 出现一次）、`confirm_ttl_seconds`、`confirm_expire_at`。
`/confirm` 返回的 `data` 关键字段：`status`、`audit_status`、`audit_model`、`audit_reason`、`audit_violations`、`audit_log_id`、`result`（业务结果）、`duplicate`、`error_message`。

### 2.3 已注册 Action（8 个）

`GET /api/zenan/write-ops/catalog` 可拿到每个 Action 的完整 `input_schema`（机器可读，以此为准）。以下为当前清单：

| action_id | 目标表 | 必填 params | 说明与权限 |
| --- | --- | --- | --- |
| `crm.lead.update_status` | `crm_lead` | `lead_id`、`target_status` | 严格状态机；`lost` 必填 `lost_reason`；`qualified→signed`/`→lost` 为高风险，需请求体 `reason`；employee 仅本人线索 |
| `crm.lead.create` | `crm_lead` | `customer_name`、`contact_info` | 新建 `status=new` 线索；姓名+手机号重复默认阻断，需 `allow_duplicate=true`；employee owner 只能是自己；成功回执号 `CJ-xxxxxx` |
| `crm.lead.upsert_from_report` | `crm_lead` | `report_id`、`owner_employee_id` | 仅 `subject_type=formal` 且报告 `eligibility=matched`；已有未合并线索只改 owner，否则新建线索；employee 只能分配给自己 |
| `crm.lead.merge` | `crm_lead` | `source_lead_id`、`target_lead_id` | 高风险、需 reason、`reversible=false`；来源线索保留并写合并日志，跟进记录迁移到目标 |
| `profile.field.update` | `profile_evidence` | `subject_type`、`subject_id`、`field_key`、`value` | 人工改画像字段并锁定（`high`，需 reason，`reversible=false`；已锁定且同值拒绝） |
| `profile.merge` | `potential_customer_profile` | `potential_id`、`formal_profile_id` | 潜在画像合并到正式画像；scope 声明 3 表；`high`，需 reason，`reversible=false` |
| `profile.rule.update` | `profile_rule` | `rule_id`、`rule_content` | 仅 admin/manager；`high`，需 reason；自动 patch 规则版本并校验 |
| `profile.review.decide` | `profile_review` | `review_id`、`review_decision`、`review_note` | 仅 admin/manager/team_leader；`medium`；`overridden` 需 `override_result_json` |

（以上仅列核心字段，`crm.lead.create` 还有 `gender/age/education_level/intended_country/intended_major/background_info/source_channel/remark/owner_employee_id/allow_duplicate`；`profile.rule.update` 还有 `rule_name/match_prompt/priority/change_summary`；`profile.review.decide` 还有 `is_misjudgment/override_result_json`。）

### 2.4 示例

```json
POST /api/zenan/write-ops/preview
{
  "action_id": "crm.lead.update_status",
  "params": { "lead_id": 1, "target_status": "contacting" },
  "conversation_id": "conv-demo",
  "turn_id": "turn-1",
  "operator_id": 7,
  "operator_role": "employee",
  "user_message": "把演示客户标记为跟进中",
  "primary_model": "qwen-plus"
}
```

返回（节选）：

```json
{
  "code": 0, "message": "ok",
  "data": {
    "request_id": "（32 位十六进制）",
    "status": "pending_confirm",
    "summary": "将客户「演示客户」#1 的状态从「新线索」改为「跟进中」",
    "changes": [{ "field": "status", "label": "状态", "before": "new", "after": "contacting" }],
    "risk_level": "medium",
    "confirm_token": "（一次性随机串，只在本次返回）",
    "confirm_ttl_seconds": 600,
    "confirm_expire_at": "2026-12-18T02:03:10"
  }
}
```

```json
POST /api/zenan/write-ops/confirm
{
  "request_id": "（上一步 request_id）",
  "confirm_token": "（上一步 confirm_token）",
  "confirm_turn_id": "turn-2",
  "conversation_id": "conv-demo",
  "operator_id": 7,
  "operator_role": "employee",
  "user_confirmation": "确认"
}
```

成功返回 `data.status="executed"`、`data.audit_status="approved"`、`data.result` 为业务结果。

---

## 3. 模块接口清单

> 每个接口的完整字段、示例和 FAQ 详见 `docs/模块功能使用说明/` 下对应使用说明；本节给接入用的统一视图。

### 3.1 EX-01 独立模型审计

`POST /api/zenan/audit/evaluate`

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `module_name` | string | 是 | 发起模块，如 `M1_profile` |
| `action_type` | string | 是 | `db_write`/`db_read`/`llm_audit`/`manual_override`/`high_risk` |
| `primary_model` | string | 是 | 主执行模型名，不得与审计模型相同 |
| `operator_id` | int | 否 | 操作人 ID |
| `target_table` / `target_id` | string / int | 否 | 目标表与记录（写库时建议填） |
| `payload` | object | 否 | 待审计快照（`user_input`/`before`/`after`/`request_id`/`keywords`/`retrieved_context` 等） |

返回 `data`：`audit_status`（`approved`/`rejected`/`pending`）、`audit_model`、`audit_reason`、`risk_level`、`violations`、`suggested_fix`、`confidence`、`latency_ms`、`request_id`、`prompt_version`、`truncated`、`audit_log_id`。
**调用方必须判断 `data.audit_status == "approved"` 才继续写库**；`pending` 也是 code 0。

### 3.2 M1-01 多格式输入 / M1-02 信息抽取

前缀 `/api/zenan`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/sources/text` | 文本输入：`content`（必填）、`source_type`（`text`/`manual`，默认 `text`）、`operator_id`、`auto_extract`（默认 true）等 |
| POST | `/sources/file` | multipart 上传文件：`file`（必填）+ `operator_id`/`auto_extract` 等；txt/md/docx/pdf 一条 source，xlsx/csv 每行一条并返回 `items`（不同步走 LLM 抽取） |
| POST | `/sources/voice` | multipart 上传音频：`file`（必填）+ 同上；经 Dify `/audio-to-text` 转写落库 |
| POST | `/sources/import` | 已解析 `record`（必填）落一条 source |
| GET | `/sources` | 列表（`operator_id`、`limit`） |
| GET | `/sources/templates/profile.csv`、`/sources/templates/profile.xlsx` | 标准字段模板下载（17 列） |
| GET | `/sources/{source_id}` | 源记录详情（含 `parse_result.segments` 与 `parse_result.extraction`） |
| POST | `/extraction/extract` | 规则+LLM 双通道抽取：`text` 或 `source_id` 二选一、`operator_id` 可选；带 `source_id` 时写回抽取结果 |
| POST | `/extraction/batch` | 批量文本规则抽取（`texts: [string]`、`operator_id`），不调 LLM |
| POST | `/extraction/parse-excel` | Excel 来源规则抽取（`source_ids: [string]`、`operator_id`），不调 LLM |
| POST | `/profile/extract` | 兼容别名，等价 `/extraction/extract` |
| POST | `/sources/{source_id}/extract` | 兼容别名，等价抽取并写回 |

抽取返回 `data` 关键字段：`fields`、`missing_fields`、`ambiguous_fields`、`warnings`、`needs_review`、`meta`（含 `llm_status`/`llm_app`/`llm_model` 等）、`source_id`；`fields.<name>` 含 `value/raw_value/status/confidence/sources/method/evidence/candidates`。
错误：参数/格式/大小 → 400/4001；`source_id` 不存在 → 404/4040；语音未配置 → 503/5000（失败记录落库并返回 `data.source_id`）；扫描件/加密 PDF → 400/4001（`parse_status=failed`）。

### 3.3 M1-03 用户画像规则引擎

前缀 `/api/zenan`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/profile/dimensions` | 14 维目录、渠道先验、易变字段、默认权重、版本号 |
| POST | `/profile/dimensions/preview` | 只计算字段置信度 + 14 维画像分（`fields`/`evidence`/`llm_dimensions`/`source_type`），不落库 |
| POST | `/profile/dimensions/judge` | 调 EX-09 对脱敏画像字段做 LLM 维度判断（`fields`/`evidence`/`operator_id`），返回 `mode`/`ok`/`model`/`llm_dimensions`/`dimensions`/`warnings`，不落库；未配/失败回退模板（`ok=false`） |
| POST | `/profile/engine/evaluate` | 核心评估：画像 + 每条启用规则的产品判定/适配分/层级/下一问；带 `subject_type`+`subject_id` 时读证据账本并默认落快照，无主体为纯函数试算 |
| GET | `/profile/engine/evidence` | 查询主体证据（`subject_type`、`subject_id` 必填；`include_inactive` 可含失效证据） |
| GET | `/profile/engine/snapshots` | 查询主体评估快照（倒序，`limit` 1–100，默认 20） |
| GET | `/profile/engine/candidates` | 按联系方式给潜在画像找可合并正式画像（`potential_id`） |
| POST | `/profile/rules/validate` | 校验规则 JSON（不写库）：`rule_content`、`product_line`、`rule_name`、`match_prompt`、`priority` 可选 |
| GET | `/profile/rules` | 规则列表（`status`=0/1、`product_line` 可选） |
| GET | `/profile/rules/{rule_id}` | 单条规则详情 |

`POST /profile/engine/evaluate` 请求字段：`stage`（`potential`/`formal`）、`fields`（object）、`evidence`（array）、`llm_dimensions`、`source_type`（默认 `agent_chat`）、`product_lines`（产品线中文全称数组）、`subject_type`、`subject_id`、`record_snapshot`（默认 true）。
返回 `data` 顶层：`stage`、`evaluated_at`、`catalog_version`、`field_catalog_version`、`prior_version`、`portrait_confidence`、`fields`、`warnings`、`dimensions`、`products`。
`products[]` 字段：`product_line`、`rule_id`、`rule_name`、`rule_version`、`stage`、`eligibility`、`eligibility_label`、`fit_score`、`coverage`、`fit_confidence`、`tier`、`tier_label`、`dimensions`、`missing_dimensions`、`missing_fields`、`tracks`、`next_questions`、`reasons`、`rule_errors`、`score_model_source`。
`fields.<name>`：`{value, confidence, needs_review, locked, locked_by, candidates}`。
写操作（走 2 节网关）：`profile.field.update`、`profile.merge`。错误：非法 stage/规则校验失败/字段不可归一化/联系方式冲突 → 400/4001；主体或 rule_id 不存在 → 404/4040；越权 → 403/4030；已合并潜在画像改字段/合并到不同正式画像 → 409/4090。

### 3.4 M1-04 产品匹配与细分专业推荐

前缀 `/api/zenan/recommendation`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/catalog` | 产品线目录摘要（可选 query `product_line`）：`catalog_version`、`total`、`items` |
| GET | `/catalog/{product_line}` | 产品线详情：`overview`/`target_students`/`service_features`/`tracks`（德国含 16 个细分方向） |
| POST | `/recommend` | 动态推荐 |

`POST /recommend` 请求：`fields`、`evidence`、`llm_dimensions`、`source_type`（默认 `agent_chat`）、`stage`、`product_lines`、`subject_type`、`subject_id`、`top_n`（默认 3）、`view`（`external`/`internal`，默认 external）、`include_not_matched`（默认 false）、`include_details`（默认 true）、`record_snapshot`（默认 false）。
返回 `data` 顶层：`catalog_version`、`view`、`stage`、`generated_at`、`portrait_confidence`、`products_total`、`top_n`、`recommendations`、`other_products`、`next_questions`、`disclaimer`。推荐项含 `product_line`、`eligibility`、`eligibility_label`、`match_degree`、`match_label`、`confidence`、`coverage` 等；`external` 视角不返回内部维度/规则 id/条件，`internal` 才返回。
错误：未知产品线 → 400/4001；主体不存在 → 404/4040。

### 3.5 M1-05 人工复核与规则迭代

前缀 `/api/zenan/profile/reviews`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET / PUT | `/config` | 抽样复核配置（单行 id=1；PUT 仅 admin/manager）：`operator_id`、`operator_role`，以及 `enabled/sample_rate/product_line/sample_mode/confidence_threshold` |
| POST | `/sample/preview` | 抽样候选预览（不写库）：`operator_id`、`operator_role`、`limit`（默认 20）、`sample_mode`（random/low_confidence/high_risk/mixed）、`sample_rate`、`product_line`、`confidence_threshold` |
| POST | `/sample/apply` | 确认后批量创建 pending 复核任务（同 `snapshot_id+product_line` 幂等跳过） |
| POST | ``（集合路径） | 人工创建复核任务：`subject_type`、`subject_id`、`operator_id`、`operator_role`、`product_line` |
| GET | ``（集合路径） | 复核任务列表：`review_status`/`review_decision`/`product_line`/`rule_id`/`subject_type`/`subject_id`/`is_misjudgment`/`created_after`/`created_before`/`limit`/`offset` |
| GET | `/misjudgments` | 误判样本集（`product_line`/`rule_id`/`review_decision`/日期/分页） |
| GET | `/{review_id}` | 复核任务详情（含 `auto_result_json`、`override_result_json`） |
| POST | `/{review_id}/rule-edit/draft` | 自然语言规则修改草案（EX-04 / Mock，不写库）：`operator_id`、`operator_role`、`instruction`、可选 `proposed_rule_content`；返回 `write_ops_preview_payload` |

写操作（走 2 节网关）：`profile.review.decide`、`profile.rule.update`（见 2.3）。
错误：权限不足 → 403/4030；手动创建已有 pending → 409/4090；`overridden` 缺 `override_result_json` → 400/4001；草案校验失败返回 `ok=false` 与 `validation.errors`。

### 3.6 M1-06 结果输出与系统回写

前缀 `/api/zenan/reports`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/generate` | 生成单客户研判报告并落库 `customer_report`：`subject_type`（`formal`/`potential`）、`subject_id`、可选 `product_line`、`polish`（默认 true）、`record_snapshot`（默认 false）、`operator_id`；返回 `report_id`、`llm_mode` 等 |
| POST | `/export` | 批量导出 Excel（16 列固定口径）：`subject_type`、`subject_ids`、`product_line`、`polish`（默认 false）、`operator_id`；返回二进制，响应头 `X-Report-Row-Count` |
| GET | ``（集合路径） | 报告列表：`subject_type`/`subject_id`/`product_line`/`limit`/`offset` |
| GET | `/{report_id}` | 报告详情（生成时快照） |

报告 JSON 不含内部口径（`dimensions`/`score_model`/`fit_confidence`/`coverage` 等）；推荐理由润色失败自动回退模板（`llm.mode=template`），不阻断报告。`polish=true` 时同时调 EX-06 生成报告叙述，写入 `report.narrative`（`summary`+`sections`）与 `report.narrative_llm`（`mode/ok/model/error`）；规则结论是唯一裁决，EX-06 失败自动回退模板叙述（`narrative_llm.mode=template`）。
CRM 回写走 `crm.lead.upsert_from_report`（见 2.3）。错误：参数/未知产品线/回写条件不满足 → 400/4001；主体/报告/跟进人不存在 → 404/4040；权限不足 → 403/4030。

### 3.7 M1-07 客户查重与归并

前缀 `/api/zenan/dedupe`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/check` | 按姓名+手机号查重：`customer_name`、`contact_info`、`exclude_lead_id`、`limit`（默认 20） |
| POST | `/batch` | 批量查重：`items`（`[{customer_name, contact_info, exclude_lead_id}]`）、`limit` |
| GET | `/leads/{lead_id}` | 对某条线索查重（`limit` 可选） |
| GET | `/merge-logs` | 归并留痕（`source_id`/`target_id`/`limit`/`offset`） |

`/check` 返回 `data`：`input`（`customer_name`、掩码后的 `phone`）、`is_duplicate`、`match_level`（`exact` 才为完全重复）、`suggested_action`（`confirm_merge`/`review_then_merge_or_create`/`create_new`）、`matched_by`、`candidates`。
合并走 M3-12 网关 `crm.lead.merge`（`high`、需 reason、`reversible=false`），不物理删除来源线索。

### 3.8 M1-08 数据脱敏与合规

前缀 `/api/zenan/compliance`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/policy` | 角色能力矩阵、脱敏策略、留存默认值与可清理类型 |
| POST | `/reveal` | 明文揭示：`target_type`（`lead`/`potential`/`formal`/`source`）、`target_id`、`fields`（可选）、`purpose`（必填）、`operator_role`（须 admin/manager + 有效授权），写访问日志，响应豁免脱敏 |
| GET | `/retention` | 留存期配置列表（自动补 6 类默认：customer_source 365、lead 730、profile 730、ai_audit_log 730、compliance_access_log 730、write_operation_log 730 天） |
| PUT | `/retention/{data_type}` | 修改留存：`retention_days`、`enabled`（默认 true）、`purpose`、`operator_id`、`operator_role`（admin/manager） |
| POST | `/retention/cleanup` | 按留存期清理：`dry_run`（默认 true）、`data_types`（可选）、`purpose`、`operator_id`、`operator_role`（真正删除仅 admin）；支持 `customer_source`/`ai_audit_log`/`compliance_access_log`/`write_operation_log` |
| POST / GET | `/authorizations` | 登记/查询授权：POST 必填 `operator_role`（admin/manager），`subject_type`（默认 lead）、`subject_id`、`auth_type`、`auth_ref`、`scope`、`expires_at` 等；GET 需 `operator_role`
| POST | `/authorizations/{authorization_id}/revoke` | 撤销授权：`operator_role`（必填）、`purpose`、`operator_id` |
| GET | `/access-logs` | 访问/导出/揭示/清理日志：`operator_role`（必填）、`action`、`target_table`、`target_id`、`operator_id`、`limit` |

错误：无权限/无有效授权 → 403/4030；缺 purpose/非法 data_type 或天数 → 400/4001；记录不存在 → 404/4040。

### 3.9 M1-09 效果统计与规则迭代

前缀 `/api/zenan/stats`（只读，不改库、不写审计）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/overview` | 处理量、符合率、字段缺失率、人工改判、规则触发分布；参数 `start_date`/`end_date`/`product_line`。`data` 顶层：`period`、`product_line`、`generated_at`、`processing`、`match`、`field_missing`、`manual_override`、`rule_triggers` |
| GET | `/badcases` | 按 ISO 周输出误判 badcase；`weeks`（1–52，默认 8）、`end_date`、`product_line`、`max_items_per_week`（1–200）；`data` 顶层：`weeks`、`product_line`、`window`、`total`、`weekly` |
| POST | `/backtest` | 候选规则回测：`rule_id` 或 `rule_content` 至少一个，可选 `product_line`/`start_date`/`end_date`/`latest_only`（默认 true）/`sample_limit`（默认 20）；返回 `matched_before/after`、`eligibility_transitions`、`tier_transitions`、变化样例 |

错误：日期非法/`start_date>end_date`/参数越界/规则校验失败 → 400/4001；`rule_id` 不存在 → 404/4040。

### 3.10 M1-10 批量任务与失败处理

前缀 `/api/zenan/batch`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/jobs` | 创建批量任务：`job_type`（`extract_source`/`evaluate_subject`/`generate_report`）、`items`（1–1000 条对象）、`params`、`run_async`（默认 true）、`created_by`、`created_role` |
| POST | `/jobs/excel` | multipart 上传 Excel/CSV，每行一条 `extract_source`（`file`、`run_async`、`created_by`、`created_role`） |
| POST | `/jobs/files` | multipart 上传多个文档（`files` 数组：pdf/docx/txt/md/xlsx/csv），每文件一条 `extract_source` |
| GET | `/jobs` | 任务列表：`status`/`job_type`/`limit`（≤100）/`offset` |
| GET | `/jobs/{job_id}` | 轮询进度与条目（`include_items` 默认 true） |
| POST | `/jobs/{job_id}/retry` | 只重试失败条目：`item_ids`（可选）、`run_async`（默认 true） |
| POST | `/jobs/{job_id}/cancel` | 取消未结束任务 |
| GET | `/jobs/{job_id}/failed-items` | 查看失败条目（`input_summary` 已脱敏） |
| GET | `/jobs/{job_id}/failures/export` | 失败清单 xlsx 下载，响应头 `X-Batch-Failed-Count` |

`items` 按 `job_type`：
- `extract_source`：`{"source_id": 65}` / `{"record": {...}}` / `{"file_name": "a.pdf", "file_base64": "..."}` / `{"text": "..."}`
- `evaluate_subject`：`{"subject_type": "formal", "subject_id": 1, "product_lines": [...], "stage": "..."}`
- `generate_report`：`{"subject_type": "formal", "subject_id": 1, "product_line": "...", "polish": false}`

任务状态：`pending/running/completed/partial_success/failed/cancelled`；条目 `pending/success/failed`；轮询返回含 `job_id`、`status`、`total`、`processed`、`succeeded`、`failed`、`pending`、`progress_percent`、`items[]` 等；失败条目 `attempts` 递增。
错误：参数/已结束任务取消 → 400/4001；任务不存在 → 404/4040；运行中重试 → 409/4090；没有可重试失败条目 → 400/4001。
边界：后台线程在服务进程内，重启后未完成 `running` 任务不会自动续跑；批量接口当前未接登录态鉴权。

### 3.11 M3-01 意向客户录入 / M3-02 查询 / M3-03 状态更新与历史

前缀 `/api/zenan/leads`：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/intake/preview` | 文本录入预览（只读）：`operator_id`（必填）、`operator_role`（默认 employee）、`text`/`fields`（二选一）、`owner_employee_id`、`source_channel`；EX-08 口语解析补充字段与追问（字段优先级 显式 > EX-08 > EX-02）；返回 `needs_confirmation`、`preview`、`write_op`、`intake_llm`、`intake_confidence`、`follow_up_questions`，不写库 |
| POST | `/intake/voice/preview` | 语音录入预览（multipart）：`file`（必填）、`operator_id`（必填）、`operator_role`、`owner_employee_id`、`source_channel`；ASR 转写后同文本预览，不持久化 |
| GET / POST | `/search` | 自然语言查询：GET 需 `query`、`operator_id`、`operator_role`、`limit`；POST 体 `{query, operator_id, operator_role, limit}`；规则解析打底 + EX-07 LLM 补漏（规则优先）；返回 `data.query`、`data.parsed`（`filters`、`mine`、`notes`、`sort`、`llm`）、`data.result`（`total/items/limit/offset/scope`） |
| GET | ``（集合路径） | 条件列表：`operator_id`（必填）、`operator_role`、`name`、`phone`、`owner_employee_id`、`status`、`intended_country`、`start_time`、`end_time`、`keyword`、`mine`、`include_merged`、`limit`、`offset` |
| GET | `/{lead_id}` | 线索详情（`operator_id`、`operator_role` 必填/可选）：owner、画像摘要、`latest_report`、`follow_ups`、`status_history` 等 |
| GET / POST | `/{lead_id}/history` | 状态历史：GET 查询参数 `operator_id`、`operator_role`；POST 体 `{operator_id, operator_role}`；包含 `crm.lead.create` 与 `crm.lead.update_status` 已执行记录（`from_status=null→new` 等） |
| GET | `/meta/fields` | 22 个画像字段顺序与 `education_levels` 学段字典 |

写操作（走 2 节网关）：新建 `crm.lead.create`、改状态 `crm.lead.update_status`（见 2.3）。新建线索成功会在 `write_operation_log` 回填 `target_id`，因此 `/history` 会出现 `action=create` 事件。
错误：重复线索未允许 → 409/4090（用 `allow_duplicate=true` 或先查重合并）；跟进人非员工/必填缺失等 → 400/4001；越权 → 403/4030；列表/详情不可见范围由服务端强制。
注意：列表/详情/历史响应中的手机号等已经过脱敏中间件，预览返回的 `write_op.params` 里若接触手机号也可能是掩码，**构造写操作时要用原始明文**。

### 3.12 其他

- `GET /health`：服务健康检查与模块开关。
- `GET /openapi.json`、`GET /docs`、`GET /redoc`：接口机器规范与文档。
- 写操作清单也可随时通过 `GET /api/zenan/write-ops/catalog` 获取（含每个 Action 的 `input_schema`）。

---

## 4. 典型接入流程

### 4.1 客户资料 → 画像 → 推荐 → 报告

1. `POST /api/zenan/sources/text`（或 `/sources/file`、`/sources/voice`）入库，`auto_extract=true` 时自动抽取并落证据。
2. `POST /api/zenan/profile/engine/evaluate`（传 `subject_type` + `subject_id` 或直接传 `fields`）得到画像维度与各产品线 `products`。
3. `POST /api/zenan/recommendation/recommend`（可传 `subject_type` + `subject_id`，`view=external|internal`）得到推荐列表。
4. `POST /api/zenan/reports/generate` 生成报告；`POST /api/zenan/reports/export` 批量导出 Excel。
5. 若报告 `eligibility=matched`，`crm.lead.upsert_from_report` 走网关回写线索/分配跟进人。

### 4.2 新建意向客户（M3-01 + M3-12）

1. `POST /api/zenan/leads/intake/preview`（文本或语音预览）→ 拿到 `write_op.params`。
2. `POST /api/zenan/write-ops/preview`，`action_id="crm.lead.create"`，`params=write_op.params`。
3. 用户确认后 → `POST /api/zenan/write-ops/confirm`。
4. 判断 `data.status=="executed"`；`data.result` 里有 `lead_id` 和 `receipt_no`（`CJ-xxxxxx`）。
5. `GET /api/zenan/leads/{lead_id}/history` 确认 `create` 事件已落库。

### 4.3 状态更新（M3-03）

`crm.lead.update_status` 走 `preview → confirm`；`new→contacting→qualified→signed` 逐步推进，任意非终态→`lost`；`qualified→signed`/`→lost` 必须提供 `reason`，`lost` 还要 `lost_reason`。

### 4.4 查重与合并（M1-07）

1. `POST /api/zenan/dedupe/check`（或 `GET /api/zenan/dedupe/leads/{lead_id}`）确认是否重复。
2. 顾问确认合并 → `crm.lead.merge` 走 `preview → confirm`（`high`、需 reason）。
3. `GET /api/zenan/dedupe/merge-logs` 查看归并留痕。

### 4.5 批量处理（M1-10）

`POST /api/zenan/batch/jobs`（或 `/jobs/excel`、`/jobs/files`）→ 轮询 `GET /api/zenan/batch/jobs/{job_id}` → 失败条目 `GET /failed-items` 或 `/failures/export` → `POST /retry` 只重跑失败条目。

---

## 5. 已知边界与注意事项

1. **登录态鉴权未接入**：见 1.4。生产前必须补齐或在可信网关后部署；当前 `operator_role` 是调用方传入的，不能暴露到不可信网络。
2. **写操作必须走网关**：直接调用 `write-ops/*` 以外的方式改业务表不会触发审计/日志，禁止。调用方不要把 `confirm` 注册成 LLM 可自由调用的工具；确认必须来自用户下一轮消息。
3. **审计模型隔离**：`primary_model` 不得等于审计模型；审计失败/待人工时不写库，不要只看 `code=0`。
4. **脱敏**：列表/详情/导出默认掩码；写入请用原始明文，不要用掩码值；明文揭示需 purpose + 授权 + 权限。
5. **LLM 抽取依赖 Dify**：`/extraction/extract` 的 LLM 通道（EX-02）与语音转写（`/audio-to-text`）由 Dify 提供；未配置时可能降级/Mock 或 503。`/health` 的 `llm_extract_mode` 可判当前模式。
6. **批量任务**：线程运行在服务进程内，服务重启后 `running` 任务不会自动续跑；任务历史无自动清理；当前无登录鉴权。
7. **M1 文件/音频不落盘**：当前不保存 `file_url`，需要留档/回放后续再补；PDF 只支持文字版（不做 OCR）。
8. **产品线名称是中文全称**，传错会返回 400/`未知产品线`；`stage` 只接受 `potential`/`formal`。

---

## 6. 文档索引

- 各模块使用说明：`docs/模块功能使用说明/`
  - EX-01、M3-12、M1-01-M1-02、M1-03（含机制详细说明）、M1-04、M1-05、M1-06、M1-07、M1-08、M1-09、M1-10、M3-01、M3-02、M3-03
- 开发 README：`backend/zenan_service/README.md`（每个接口的详细字段与示例、配置项、启动/验证）
- 使用说明规范：`docs/模块功能使用说明/使用说明文档规范.md`
- 机器可读：`http://127.0.0.1:8002/openapi.json`

---

## 7. 维护约定

- 新增/修改接口时同步更新本文件对应章节、`backend/zenan_service/README.md`、对应模块使用说明，并跑 `python -m pytest backend/zenan_service/tests -q`（当前 165 项）。
- 新增写操作 Action 时必须注册到 `ActionRegistry`、在 `write_ops/catalog` 可见，并在 2.3 表补一行；`scope` 必须如实声明受影响表。
- 本文档字段以运行中的 `/openapi.json` 与代码 schema 为准；若发现不一致，以代码 + OpenAPI 为准并提 issue/更新文档。
