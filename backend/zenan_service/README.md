# zenan_service — 独立模型审计 + 写操作安全 + 信息抽取 + 画像规则引擎 + 产品推荐 + 人工复核 + 结果输出 + 查重归并 + 合规脱敏 + 效果统计 + 批量任务 + 意向客户服务

智选留学平台的应用服务之一（紫南同学负责，端口 `8002`），包含十五个功能模块：

1. **EX-01 独立模型审计**：在主模型完成操作后，由**独立审计模型**只读复核，返回 `approved` / `rejected` / `pending`；只有正式模式拿到 `approved`、真实正整数 `audit_log_id` 和非空 `audit_model` 才允许继续写库。正式路径调用俊杰 M0-04 `POST /api/junjie/audit/check`，审计表由俊杰落库；旧的 Dify 客户端/DSL 只保留兼容回归。
2. **M3-12 写操作安全机制**：所有改库操作走「预案 preview（只读）→ 用户确认 confirm（一次性令牌）→ 独立模型审计 → 事务写库 → 操作日志 → 可选补偿」。助手（LLM）只能生成预案，不能直接写库。
3. **M1-01 多格式输入与预处理**：单条粘贴文本、文件上传（txt/md/docx/pdf/xlsx/csv）、Excel/CSV 导入、**语音输入**（Dify 内置 `/audio-to-text` 转写）→ 解析后落 `customer_source`（zenan 自有表）。
4. **M1-02 信息抽取与标准化**：规则抽取 + Dify LLM 抽取（EX-02）双通道比对合并；标准字段统一口径；每字段带原文 evidence；冲突保留候选并标 `ambiguous` / `needs_review`。
5. **M1-03 用户画像规则引擎**：14 维画像分（渠道先验置信度 + 证据合并）+ 产品硬门槛四态（符合/待补充/不符合/无法判断）+ 适配分/覆盖度/层级/下一问；证据账本 `profile_evidence` 与评估快照 `profile_eval_snapshot`、M1-02 自动写证据+缓存回写、员工改字段 / 潜在→正式合并走 M3-12 写操作网关（EX-01 审计）。纯函数计算，不调 Dify/LLM；规则 JSON 先校验再同步 `profile_rule`。
6. **M1-04 产品匹配与细分专业推荐**：基于规则引擎的动态推荐；产品目录（两条产品线、新加坡 5 通道、德国 16 个细分专业）、外部/内部视角、Top-N 排序、`subject_type+subject_id` 读画像或字段直接传入。
7. **M1-05 人工复核与规则迭代**：抽样复核配置、四种抽样模式、人工复核任务、通过/改判/标记无效结论、误判样本集、自然语言规则修改草案（EX-04），复核结论与规则修改均走 M3-12 写操作网关。
8. **M1-06 结果输出与系统回写**：单客户研判报告（落库 `customer_report`，可多版本）、16 列固定口径 Excel 批量导出、推荐理由 EX-05 润色（失败自动回退模板）、合格正式客户经 M3-12 写操作网关回写 CRM 线索并分配跟进人。
9. **M1-07 客户查重与归并**：按「姓名 + 手机号双重认证」查重（只读工具，支持单查/对线索查/批量查），疑似重复由顾问确认后经 M3-12 网关把来源线索合并进目标线索并留痕（不删原记录、跟进记录迁移、来源保留）。
10. **M1-08 数据脱敏与合规**：所有 JSON 列表/详情/日志响应与 Excel 导出统一脱敏（手机号/邮箱/证件号/微信等，兼容各服务字段名）；按角色控制查看权限，明文仅在 admin/manager + 处理目的 + 有效授权时经 reveal 接口返回并留痕；客户数据授权登记/撤销/有效期；研判原始文件与日志留存期配置与到期清理（dry_run/执行）。
11. **M1-09 效果统计与规则迭代**：只读统计处理量、符合率、字段缺失率、人工改判率、各规则触发分布；按 ISO 周输出误判 badcase；把候选规则（`rule_content` 或规则库 `rule_id`）回放到历史快照做对比回测（不改库、不写审计）。
12. **M1-10 批量任务与失败处理**：大批量 Excel/CSV（按行）与 PDF/文档（按文件）建异步批量任务并轮询进度；单条失败隔离（独立 try/except + 独立事务）；只重试失败条目（`attempts` 留痕）；失败清单导出 Excel（输入摘要脱敏）。
13. **M3-01 意向客户录入**：文本/语音录入预览（复用 M1-02 抽取与 Dify ASR），映射为 `crm.lead.create` 写操作参数；经 M3-12 网关「预览 → 用户确认 → EX-01 审计 → 执行」写入 `crm_lead`，校验必填/跟进人权限、姓名+手机号重复默认阻断、生成录入回执 `CJ-xxxxxx` 与 `create` 状态历史。
14. **M3-02 意向客户查询**：按角色可见范围（admin/manager 全部、team_leader 同部门、employee 本人）查询线索列表/详情/字段字典，支持常规条件筛选与自然语言查询（手机号/姓名/状态/国家/我的客户/按最近跟进），详情聚合画像摘要、最新报告、跟进记录与状态历史。
15. **M3-03 状态更新与历史**：`crm.lead.update_status` 写操作，严格状态机 `new→contacting→qualified→signed`（任意非终态→lost，流失必填原因、终态不可改），高风险流转必填业务理由；角色/归属校验；每次变化经网关留痕，可查完整状态历史（含 create 事件）。

> 面向使用者的操作说明：
> - 2026-12-19 合流联调修复：[docs/模块功能使用说明/zenan_合流联调修复_使用说明.md](../../docs/模块功能使用说明/zenan_合流联调修复_使用说明.md)（鉴权、CORS、俊杰审计、SQL/seed 修复以此为准；下文若有早期 Dify 审计/无鉴权/直写 `ai_audit_log` 表述，均以本说明和该文档为准）
> - API 接入文档（整合全部接口）：[docs/zenan_service_API接入文档.md](../../docs/zenan_service_API接入文档.md)
> - EX-01：[docs/模块功能使用说明/EX-01_独立模型审计_使用说明.md](../../docs/模块功能使用说明/EX-01_独立模型审计_使用说明.md)
> - M3-12：[docs/模块功能使用说明/M3-12_写操作安全机制_使用说明.md](../../docs/模块功能使用说明/M3-12_写操作安全机制_使用说明.md)
> - M1-01/M1-02：[docs/模块功能使用说明/M1-01-M1-02_多格式输入与信息抽取_使用说明.md](../../docs/模块功能使用说明/M1-01-M1-02_多格式输入与信息抽取_使用说明.md)
> - M1-03：[docs/模块功能使用说明/M1-03_用户画像规则引擎_使用说明.md](../../docs/模块功能使用说明/M1-03_用户画像规则引擎_使用说明.md)
> - M1-03 机制详细说明（设计理由、返回字段、权限、真实演示）：[docs/模块功能使用说明/M1-03_画像证据与研判机制_详细说明.md](../../docs/模块功能使用说明/M1-03_画像证据与研判机制_详细说明.md)
> - M1-04：[docs/模块功能使用说明/M1-04_产品匹配与细分专业推荐_使用说明.md](../../docs/模块功能使用说明/M1-04_产品匹配与细分专业推荐_使用说明.md)
> - M1-05：[docs/模块功能使用说明/M1-05_人工复核与规则迭代_使用说明.md](../../docs/模块功能使用说明/M1-05_人工复核与规则迭代_使用说明.md)
> - M1-06：[docs/模块功能使用说明/M1-06_结果输出与系统回写_使用说明.md](../../docs/模块功能使用说明/M1-06_结果输出与系统回写_使用说明.md)
> - M1-07：[docs/模块功能使用说明/M1-07_客户查重与归并_使用说明.md](../../docs/模块功能使用说明/M1-07_客户查重与归并_使用说明.md)
> - M1-08：[docs/模块功能使用说明/M1-08_数据脱敏与合规_使用说明.md](../../docs/模块功能使用说明/M1-08_数据脱敏与合规_使用说明.md)
> - M1-09：[docs/模块功能使用说明/M1-09_效果统计与规则迭代_使用说明.md](../../docs/模块功能使用说明/M1-09_效果统计与规则迭代_使用说明.md)
> - M1-10：[docs/模块功能使用说明/M1-10_批量任务与失败处理_使用说明.md](../../docs/模块功能使用说明/M1-10_批量任务与失败处理_使用说明.md)
> - M3-01：[docs/模块功能使用说明/M3-01_意向客户录入_使用说明.md](../../docs/模块功能使用说明/M3-01_意向客户录入_使用说明.md)
> - M3-02：[docs/模块功能使用说明/M3-02_意向客户查询_使用说明.md](../../docs/模块功能使用说明/M3-02_意向客户查询_使用说明.md)
> - M3-03：[docs/模块功能使用说明/M3-03_状态更新与历史_使用说明.md](../../docs/模块功能使用说明/M3-03_状态更新与历史_使用说明.md)

## 调用链

### EX-01 独立模型审计

```
所有 /api/zenan/* 业务接口（/health 除外）
  → 校验 X-Session-Token → 俊勤 M0-05 verify-context（Mock 模式用内置演示账号）
  → 认证开启时用可信 identity 覆盖自报 operator_id / operator_role
业务模块(M1/M2/M3)
  POST /api/zenan/audit/evaluate
    → 确定性校验（模型隔离 / 提示词注入）      ← 不通过直接 rejected，不请求审计模型
    → 脱敏 + 截断（手机/邮箱/身份证/密码/Token，默认 20000 字符）
    → MOCK_BASE_SERVICES=false：POST 俊杰 M0-04 /api/junjie/audit/check
       （approved 必须带真实正整数 audit_log_id + 非空 audit_model，缺则 pending）
    → MOCK_BASE_SERVICES=true：本地 MockAuditClient，固定 approved / mock-audit / 无日志编号
    → 返回；正式写前审计不再由本服务调 Dify 或直写 ai_audit_log
```

### M3-12 写操作安全

```
用户聊天（识别到改库意图）
  → 助手调用 POST /api/zenan/write-ops/preview（只读）
      → 权限 / 状态机 / 必填字段校验 → 生成 before/after/changes + request_id + 一次性 confirm_token（10 分钟）
  → 用户在新一轮聊天中确认（前端确认卡片或回复“确认”）
  → 编排层确认处理器调用 POST /api/zenan/write-ops/confirm（不是 LLM 工具）
      → 校验会话/操作人/角色/令牌/预案指纹（状态漂移即失效）
      → 调独立模型审计（复用 EX-01 的 AuditService；正式模式走俊杰 M0-04 且校验真实留痕）
      → 仅 audit_status=approved 且在正式模式带回真实日志编号/模型才在事务内写库；rejected/pending/不可用均不写库
  → 操作事件日志 + 可选管理员/经理补偿（24 小时内）
```

> 团队约定（见 `docs/TEAM_DEV_GUIDE.md`）：写库动作必须经过审计且人的明确确认；聊天识别意图之外，涉及重要表单的操作不能只靠模糊聊天猜测，需结构化预案/表单补全精确参数。confirm / cancel 不得注册为 LLM 可自由调用的工具。

### M1-01 多格式输入与预处理 + M1-02 信息抽取与标准化

```
输入（文本 / 文件 / Excel-CSV / 语音 / record）
  → 确定性解析（txt·md·docx·pdf·xlsx·csv；语音先走 Dify /audio-to-text）
  → customer_source 落库（parse_status=success|failed，raw_content + parse_result{segments, text, meta}）
  → 规则抽取（标签 / 正则 / 关键词 / 结构化列）
  → LLM 抽取（EX-02_profile_extract，Dify 工作流 → outputs.extraction_result）
  → 比对合并（一致合并；冲突 ambiguous 保留双候选；仅一侧有则保留；LLM quote 原文校验）
  → 写回 parse_result.extraction；字段带 evidence / sources / status / confidence
```

- 解析阶段**不调用 LLM、不让 LLM 改写原文**；LLM 只用于语音转写（Dify 内置）和字段抽取（EX-02）。
- 输入接口默认 `auto_extract=true`，落库后自动跑规则+LLM 抽取并写回；抽取失败不影响已落库 source，只在 `parse_result.warnings` 追加提示。可传 `auto_extract=false` 关闭。
- `MOCK_BASE_SERVICES=true` 时 LLM 抽取走规则、`meta.llm_status="mock"`；真实模式需配 `DIFY_API_KEY_ZENAN_EXTRACT`（不回退审计 key），未配时 `llm_status="not_configured"`、Dify 失败降级为 `llm_status="failed"`，规则结果照常返回。
- 语音转写走 Dify 内置 `POST {dify_base_url}/audio-to-text`（multipart `file` + `user`，使用 Dify 工作空间默认语音转文字模型），**不需要 EX-03 工作流**；支持 mp3/mp4/mpeg/mpga/m4a/wav/webm；Mock 模式或未配 key 时返回明确错误、不伪造转写。
- 详细字段口径、合并规则见 `backend/zenan_service/模块设计方案/M1-02_信息抽取与标准化_方案.md`；Dify 侧见 `dify/zenan/README.md`（EX-02）。

### M1-03 用户画像规则引擎（一期：纯函数 + 二期：证据账本与写操作）

```
标准字段 / 证据（source_type + source_ref + confidence）
  → compute_field_states：渠道先验 / 同源去重 / 多源 noisy-OR(≤0.99) / 冲突降权 / 员工锁定 / 易变字段 90 天半衰期
  → derive_dimensions：规则派生 + 可选 llm_dimensions（低置信）→ 14 维 score(0-1)/confidence/conflict
  → evaluate_product：硬门槛四态（matched/needs_info/not_matched/unknown）
  → 适配分 fit_score（缺失维度不进分母）+ coverage + fit_confidence（缺失维度按 0 计）
  → tier：insufficient / review / high / medium / low + next_questions（按 w×(1-c) 取前 3）
  → 二期：evidence_service 读 profile_evidence（+ 正式画像 background_info 兼容）
        → 主体解析（显式 subject > visitor_session_id > 归一化 contact > 自动建潜在画像）
        → 自动/人工写入证据（M1-02 保存抽取时事务内写入；人工走 M3-12 网关）
        → 回写 customer_profile / potential_customer_profile 缓存；带主体评估默认落 profile_eval_snapshot
```

- 规则来源：`backend/zenan_service/rules/*.json`（schema_version=2，硬条件操作符 `eq/in/between/gte/lte`），经 `python -m backend.zenan_service.scripts.sync_profile_rules` 同步进 `profile_rule`；同 product_line+rule_version 幂等覆盖，同产品线旧版本与旧扁平 seed 规则自动停用。
- 当前已启用规则：新加坡国际本硕升学计划（5 条通道）、中德精英人才共建计划（16 个方向）。
- 二期已交付（决策 m04165 的七个点）：证据账本 `profile_evidence`、评估快照 `profile_eval_snapshot`、M1-02 自动写证据（幂等、不弹确认、不调审计）、`profile.field.update`（员工改字段→锁定证据）、`profile.merge`（潜在→正式合并）、缓存回写、`/engine/evidence` `/engine/snapshots` `/engine/candidates` 查询接口；写操作权限按 3A 矩阵（admin/manager 全量；team_leader 潜在 + 关联本人团队线索的正式画像；employee 仅本人名下线索的正式画像）。
- 未做：画像动作补偿（`reversible=false`）、历史快照/证据自动清理；不开放通用 `POST /engine/evidence`（证据由 M1-02 自动写入与 M3-12 网关写入）。
- 推荐消费：M1-04 `POST /api/zenan/recommendation/recommend` 与 `GET /api/zenan/recommendation/catalog` 已接入（见下方接口与使用说明）。

## 接口：EX-01 独立模型审计

`POST /api/zenan/audit/evaluate`

请求体：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| module_name | string | 是 | 发起模块，如 `M1_profile` |
| operator_id | int | 否 | 操作人 ID |
| action_type | string | 是 | `db_write` / `db_read` / `llm_audit` / `manual_override` / `high_risk` |
| target_table | string | 否 | 目标表；写库时建议必填 |
| target_id | int | 否 | 目标记录 ID |
| primary_model | string | 是 | 执行操作的主模型名（不能与审计模型相同） |
| payload | object | 否 | 待审计操作快照（`user_input` / `before` / `after` / `request_id` / `keywords` / `retrieved_context` 等） |

响应结构：`{"code": ..., "message": ..., "data": {...}}`

| 场景 | HTTP | code | data.audit_status |
| --- | --- | --- | --- |
| 审计通过 | 200 | 0 | `approved` |
| 审计驳回（模型判定 / 同模型 / 注入） | 200 | 4003 | `rejected` |
| 转人工（needs_human / 低置信度 / 输出无法解析） | 200 | 0 | `pending` |
| 俊杰 M0-04 不可用/超时/未配置，或 approved 缺真实日志编号/审计模型 | 200 | 5000 | `pending`（标记 `AUDIT_LLM_UNAVAILABLE` 或 `AUDIT_LOG_MISSING`） |
| 参数校验失败 | 400 | 4001 | `null` |
| 服务内部异常 | 500 | 5000 | `null` |
| 缺少/无效 X-Session-Token | 401 | 4010 | `null` |
| 登录身份权限不足 | 403 | 4030 | `null` |
| 共享身份服务不可用 | 503 | 5030 | `null` |

> **调用方必须判断 `data.audit_status == "approved"` 才继续写库**；不要只看 `code == 0`，因为 `pending` 也是 code 0。

`data` 字段：`audit_status`、`audit_model`、`audit_reason`、`risk_level`（low/medium/high）、`violations`（如 `AUDIT_MODEL_SAME_AS_PRIMARY`、`PROMPT_INJECTION_SUSPECTED`、`LOW_CONFIDENCE`、`NEEDS_HUMAN`、`AUDIT_LLM_UNAVAILABLE`、`AUDIT_OUTPUT_INVALID`、`AUDIT_LOG_MISSING`）、`suggested_fix`、`confidence`、`latency_ms`、`request_id`、`prompt_version`、`truncated`、`audit_log_id`（正式模式由俊杰 M0-04 返回的真实日志主键；Mock 或失败时为 null。zenan 不再直写 `ai_audit_log`）。

## 接口：M3-12 写操作安全

前缀 `/api/zenan/write-ops`，统一返回 `{"code": ..., "message": ..., "data": {...}}`。

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/catalog` | GET | 列出已注册的写操作 Action（当前：`crm.lead.update_status`） |
| `/preview` | POST | 生成写操作预案 + 一次性确认令牌（不写业务表） |
| `/confirm` | POST | 校验令牌/会话/操作人/权限/状态机/预案指纹 → 审计 → 事务写库（幂等） |
| `/cancel` | POST | 取消未执行的预案（已取消幂等返回 `already_cancelled`） |
| `/compensate/preview` | POST | 针对已执行操作发起补偿预案（仅 admin/manager，24h 窗口内） |
| `/{request_id}` | GET | 查询操作状态与事件流（不返回 `confirm_token`） |

写操作错误/状态映射：

| 场景 | HTTP | code | data.status |
| --- | --- | --- | --- |
| 预案生成成功 / 取消失败前校验通过 | 200 | 0 | `pending_confirm` / `cancelled` |
| 确认成功（审计通过并写库） | 200 | 0 | `executed` |
| 确认幂等重放（已执行） | 200 | 0 | `executed`（`duplicate=true`） |
| 审计转人工/低置信度/输出无效 | 200 | 0 | `pending_audit`（不写库，可补齐后重试） |
| 审计驳回（模型判定 / 同模型 / 注入） | 200 | 4003 | `rejected` |
| 参数/状态机/会话校验失败 | 400 | 4001 | null |
| 权限不足 / 越权拦截 | 403 | 4030 | null |
| 写操作不存在 | 404 | 4040 | null |
| 令牌过期或已用 / 数据/状态冲突 / 预案过期 | 409 | 4090 | null 或已标记 `failed` |
| 写库失败 / 内部异常 | 500 | 5000 | null |
| 审计不可用/超时（降级转人工） | 503 | 5000 | `pending_audit` |

> **调用方必须判断 `data.status == "executed"` 才视为已写库**。`code=0` 的 `pending_audit` 不写库；`code=4003` 时 `data.status=rejected` 也不写库。

当前 Action：`crm.lead.update_status`（Owner 表 `crm_lead`）
- 状态机：`new → contacting → qualified → signed`；任意非终态 `→ lost`；`signed` / `lost` 为终态不可再流转。
- 必填：`lead_id`、`target_status`；`lost` 必须 `params.lost_reason`；`high_risk`（`qualified→signed` 或 `→lost`）必须请求体 `reason`。
- 权限：`admin` / `manager` 任意线索；`employee` 仅本人负责（`crm_lead.owner_employee_id == operator_id`）；`team_leader` / `student` 拒绝。
- `action_type`：`high_risk`（`qualified→signed`、`→lost`）否则 `db_write`。
- 补偿：仅 `admin` / `manager`，原操作必须 `executed` 且未补偿、确认时间在窗口内（默认 1440 分钟），且当前目标状态仍等于原操作 `after` 才能恢复；`operation_kind=compensate` 的补偿记录执行后原记录变 `compensated`。

数据表：`write_operation_log`、`write_operation_event`，DDL 在 `sql/zenan_ddl.sql`（MySQL 8.0，`CREATE TABLE IF NOT EXISTS`，只增不改删）。数据库连接复用 `DB_DSN` 或 `MYSQL_*`；连接失败时按 `ZENAN_DB_FALLBACK` 降级本地 SQLite（`backend/zenan_service/data/zenan_dev.db`，自动建表，仅自测用）。

## 接口：M1-01 多格式输入与 M1-02 信息抽取

前缀 `/api/zenan`，统一返回 `{"code": ..., "message": ..., "data": {...}}`。

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/sources/text` | POST | 单条文本输入（`content`、可选 `source_type=text|manual`、`operator_id`、`auto_extract=true`） |
| `/sources/voice` | POST | multipart 上传音频（`file`、`operator_id`、`auto_extract=true`）→ Dify `/audio-to-text` 转写并落 `customer_source` |
| `/sources/file` | POST | multipart 上传文件（`file`、`operator_id`、`auto_extract=true`）；txt/md/docx/pdf 落一条 source；xlsx/csv 每行一条 source（返回 `items`，不做同步 LLM 抽取） |
| `/sources/import` | POST | 已解析 record dict（`record`、`operator_id`、`auto_extract=true`）落一条 source |
| `/sources` | GET | 源记录列表（`operator_id`、`limit`） |
| `/sources/templates/profile.csv`、`/sources/templates/profile.xlsx` | GET | 模板下载（17 列标准表头） |
| `/sources/{source_id}` | GET | 源记录详情（含 `parse_result.segments` / `parse_result.extraction`） |
| `/extraction/extract` | POST | 规则+LLM 双通道抽取（`text` 或 `source_id` 二选一，`operator_id` 可选）；带 `source_id` 时写回 `parse_result.extraction` |
| `/extraction/batch` | POST | 批量文本规则抽取（不调用 LLM） |
| `/extraction/parse-excel` | POST | Excel 导入 source 的规则字段抽取（不调用 LLM） |
| `/profile/extract` | POST | 兼容别名，等价 `/extraction/extract` |
| `/sources/{source_id}/extract` | POST | 兼容别名，等价 `/extraction/extract` + `source_id`（抽取并写回） |

- 错误映射：参数/文件格式/大小错误 → HTTP 400 `code=4001`；`source_id` 不存在 → HTTP 404 `code=4040`；语音未配置（Mock 或未配 ASR key）→ HTTP 503 `code=5000` 且失败记录落库并返回 `data.source_id`；PDF 为扫描件/加密件 → HTTP 400 `code=4001`（失败记录保留，`parse_status=failed`）。
- 抽取结果 `data` 关键字段：`fields`、`missing_fields`、`ambiguous_fields`、`warnings`、`needs_review`、`meta`（`llm_status`/`llm_app`/`llm_model`/各计数）、`source_id`；`fields.<name>` 含 `value/raw_value/status/confidence/sources/method/evidence/candidates`。
- 输出表：`customer_source`（Owner=zenan，已有表，不改结构）；`parse_status` 仅用 `success`/`failed`；`parse_result` JSON 存 `text`、`meta`、`segments`、`fields_rule`、`warnings`，抽取结果存 `parse_result.extraction`。

## 接口：M1-03 用户画像规则引擎

前缀 `/api/zenan`，统一返回 `{"code": ..., "message": ..., "data": {...}}`。完整字段、示例与 FAQ 见使用说明。

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/profile/dimensions` | GET | 14 维目录、9 类渠道先验、易变字段/半衰期、默认产品权重、版本号 |
| `/profile/dimensions/preview` | POST | 仅计算字段置信度 + 14 维画像分（`fields`/`evidence`/`llm_dimensions`/`source_type`），不落库、不依赖规则表 |
| `/profile/dimensions/judge` | POST | 调 EX-09 对脱敏画像字段做 LLM 维度判断（`fields`/`evidence`/`operator_id`），返回 `mode`/`ok`/`model`/`llm_dimensions`/`dimensions`/`warnings`，不落库；Dify 未配或失败回退模板（`ok=false`） |
| `/profile/engine/evaluate` | POST | 核心接口：画像 + 每条启用规则的产品判定/适配分/层级/下一问；带 `subject_type`+`subject_id` 时读 `profile_evidence` 重算并默认落快照（`record_snapshot=false` 可关），无主体为纯函数试算 |
| `/profile/engine/evidence` | GET | 查询主体证据（`subject_type`/`subject_id` 必填，`include_inactive` 含 superseded/merged）；不存在 404/4040 |
| `/profile/engine/snapshots` | GET | 查询主体评估快照（倒序，`limit` 1–100 默认 20） |
| `/profile/engine/candidates` | GET | 按联系方式给潜在画像找可合并正式画像（只读，`potential_id`） |
| `/profile/rules/validate` | POST | 校验规则 JSON（不写库），返回 `{valid, errors, rule_version}` |
| `/profile/rules` | GET | 规则列表（`status`=0/1、`product_line` 可选） |
| `/profile/rules/{rule_id}` | GET | 单条规则详情（不存在 → 404/4040） |

- 写操作（走 M3-12 网关，前缀 `/api/zenan/write-ops`）：`profile.field.update`（params `{subject_type, subject_id, field_key, value}`）与 `profile.merge`（params `{potential_id, formal_profile_id}`）；都高风险、需业务理由、`reversible=false`；`profile.merge` 的 plan/审计 payload `scope` 声明 `potential_customer_profile`、`profile_evidence`、`customer_profile` 三表；`write_operation_log`/`write_operation_event` 与 `profile_evidence` 同事务落库、审计走 EX-01（默认提示词 v2）。
- 错误映射：未知 `source_type`/非法 `stage`/规则校验结构错误/字段值不可归一化/双方联系方式冲突 → HTTP 400 `code=4001`；`rule_id`/主体不存在 → HTTP 404 `code=4040`；越权/角色不满足 → HTTP 403 `code=4030`；已合并潜在画像改字段/合并到不同正式画像 → HTTP 409 `code=4090`。
- `products[]` 关键字段：`product_line, rule_id, rule_version, eligibility, eligibility_label, fit_score, coverage, fit_confidence, tier, tier_label, dimensions, missing_dimensions, missing_fields, tracks, next_questions, reasons`。
- `fields` 来自证据账本：`{value, confidence, needs_review, locked, locked_by, candidates}`；证据优先级/幂等/替代规则见 `services/profile_evidence_service.py` 与使用说明 3.6/3.7。
- 规则只读 HTTP；改规则改 `rules/*.json` 后跑同步脚本。服务每次请求实时读库，改代码后重启 uvicorn。

## 接口：M1-04 产品匹配与细分专业推荐

前缀 `/api/zenan/recommendation`：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/catalog` | GET | 两条产品线摘要（`catalog_version`、`total`、`items`） |
| `/catalog/{product_line}` | GET | 某产品线详情（`overview/target_students/service_features/tracks`；德国含 16 个细分专业） |
| `/recommend` | POST | 动态推荐：`fields/evidence/llm_dimensions/source_type/stage/product_lines/top_n/subject_type+subject_id/view/include_not_matched/include_details/record_snapshot` |

- 推荐按规则引擎实时计算：`eligibility` 四态 + `fit_score/match_degree` + `confidence/coverage` + `recommended_tracks/programs` + `next_questions`；`external` 视角不返回 `dimensions/rule_id/conditions` 等内部信息，`internal` 才返回。
- 产品目录在 `services/product_catalog.py` 静态维护，新增产品线/细分专业需要改代码并同步 `CATALOG_VERSION`。
- 错误：未知产品线 → 400/`4001`；`subject_id` 不存在 → 404/`4040`。

## 接口：M1-05 人工复核与规则迭代

前缀 `/api/zenan/profile/reviews`：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/config` | GET / PUT | 抽样复核配置（单行 `id=1`）；PUT 仅 admin/manager |
| `/sample/preview` | POST | 抽样候选预览（不写库，四种模式 random/low_confidence/high_risk/mixed） |
| `/sample/apply` | POST | 确认后批量创建 pending 复核任务（同一 `snapshot_id+product_line` 幂等跳过） |
| `` | POST | 人工创建复核任务（即时评估并写一条快照） |
| `/misjudgments` | GET | 误判样本集（`is_misjudgment=true`，含自动结果与改判结果） |
| `` | GET | 复核任务列表（按状态/结论/规则/产品线/误判/日期过滤） |
| `/{review_id}` | GET | 复核任务详情（含 `auto_result_json`、`override_result_json`） |
| `/{review_id}/rule-edit/draft` | POST | 自然语言规则修改草案（EX-04 / Mock，只读不写库），返回 `write_ops_preview_payload` |

- 写操作（走 M3-12 网关，前缀 `/api/zenan/write-ops`）：`profile.review.decide`（params `{review_id, review_decision, review_note, override_result_json, is_misjudgment}`，仅 admin/manager/team_leader，`medium` 风险）与 `profile.rule.update`（params `{rule_id, rule_content, rule_name, match_prompt, priority, change_summary}`，仅 admin/manager，`high` 风险，必须填业务理由，自动 patch 规则版本）。
- `profile.rule.update` 的审计载荷 `params` 采用提升版本后的 `resolved_params`，避免审计看到的版本与 after/changes 不一致。
- 配置：`DIFY_API_KEY_ZENAN_RULE_EDIT`、`ZENAN_RULE_EDIT_APP_NAME=EX-04_rule_edit`、`ZENAN_RULE_EDIT_TIMEOUT_SECONDS=30`；Dify 工作流 `dify/zenan/EX-04_rule_edit.yml`。
- 错误：配置/规则草案权限不足 → 403/`4030`；手动创建任务已有 pending → 409/`4090`；`overridden` 缺 `override_result_json` → 400/`4001`；草案校验失败返回 `ok=false` 与 `validation.errors`，不写库。

## 接口：M1-06 结果输出与系统回写

前缀 `/api/zenan/reports`：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/generate` | POST | 生成单客户研判报告并落库 `customer_report`（`report_id`、`llm_mode`），可选 EX-05 润色 |
| `/export` | POST | 批量导出 Excel（16 列固定口径；二进制响应，响应头 `X-Report-Row-Count`） |
| `` | GET | 报告列表（`subject_type`/`subject_id`/`product_line`/`limit`/`offset`） |
| `/{report_id}` | GET | 报告详情（生成时快照） |

- 报告 JSON 不含 `dimensions`/`score_model`/`fit_confidence`/`coverage` 等内部口径；推荐理由润色走 EX-05（`dify/zenan/EX-05_report_polish.yml`），失败自动回退规则级模板理由（`llm.mode=template`），不阻断报告。报告整体叙述由 EX-06（`dify/zenan/EX-06_report_generate.yml`）生成 `report.narrative`（`summary`+`sections`，不改规则结论、不编造、过滤内部口径词），`polish=true` 时调用，失败自动回退模板叙述（`narrative_llm.mode=template`）。
- CRM 回写动作 `crm.lead.upsert_from_report`（走 M3-12 网关 `preview → confirm`）：只接受 `subject_type=formal` 且 `eligibility=matched` 的报告；客户已有未合并线索只更新跟进人，无线索则新建 `status=new` 线索；权限角色 `admin/manager/employee`（employee 只能分配给自己，`team_leader` 不可）；`primary_model` 不能与审计模型相同。
- 错误：参数/未知产品线/回写条件不满足 → 400/`4001`；主体/报告/跟进人不存在 → 404/`4040`；权限不足 → 403/`4030`。
- `M1-06` 配置：`DIFY_API_KEY_ZENAN_REPORT_POLISH`、`ZENAN_REPORT_POLISH_APP_NAME=EX-05_report_polish`、`ZENAN_REPORT_POLISH_TIMEOUT_SECONDS=30`；Excel 导出依赖 `openpyxl`。

## 接口：M1-07 客户查重与归并

前缀 `/api/zenan/dedupe`：`POST /check`（按姓名+手机号查重）、`POST /batch`（批量查重）、`GET /leads/{lead_id}`（对某条线索查重）、`GET /merge-logs`（归并留痕）。归并动作 `crm.lead.merge` 走 M3-12 网关 `preview → confirm`，风险 high，需业务理由，`reversible=false`。


前缀 `/api/zenan/compliance`：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/policy` | GET | 角色能力矩阵、脱敏策略、留存默认值 |
| `/reveal` | POST | 明文揭示（`target_type in lead/potential/formal/source`、`target_id`、`fields`、`purpose` 必填、`operator_role` 须 admin/manager 且有 active 未过期授权）；写入 `compliance_access_log`，该接口豁免响应脱敏 |
| `/retention` | GET | 列出留存期配置（自动补齐 6 类默认值） |
| `/retention/{data_type}` | PUT | 修改留存天数（admin/manager） |
| `/retention/cleanup` | POST | 按留存期清理过期原始文件与日志（`dry_run` 默认 true；真正删除仅 admin；支持 customer_source/ai_audit_log/compliance_access_log/write_operation_log；lead/profile 仅保留配置不自动删除） |
| `/authorizations` | POST/GET | 登记/查询客户数据使用授权（admin/manager） |
| `/authorizations/{id}/revoke` | POST | 撤销授权 |
| `/access-logs` | GET | 查询访问/导出/揭示/留存清理日志（admin/manager） |

- 统一脱敏：`main.py` 的 `_pii_mask_middleware` 对所有 `application/json` 响应调用 `services/pii_mask.mask_output`（默认覆盖常见手机/邮箱/证件/微信/QQ 字段别名，其余字符串走 `mask_string` 兜底；可用 `ZENAN_PII_EXTRA_FIELDS` 追加字段名）；Excel 导出在 `ReportService._export_row` 内脱敏（非 JSON 响应不经过中间件）。
- 角色能力：`admin` 全部；`manager` 可 reveal/改留存/管授权/看日志但不能执行清理；`team_leader`/`employee`/`student` 只能看脱敏结果。
- 错误：角色无权限/无有效授权 → 403/`4030`；缺 purpose 或非法 data_type/天数 → 400/`4001`；记录不存在 → 404/`4040`。

## 接口：M1-09 效果统计与规则迭代

前缀 `/api/zenan/stats`（只读，不改库、不写审计）：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/overview` | GET | 处理量、符合率（每主体最新快照 × 产品线四态）、字段缺失率（22 个标准字段）、人工改判率、各规则/通道触发分布；支持 `start_date`/`end_date`/`product_line` |
| `/badcases` | GET | 按 ISO 周列出 `is_misjudgment=True` 的复核 badcase；参数 `weeks`（1–52，默认 8）、`end_date`、`product_line`、`max_items_per_week`（1–200） |
| `/backtest` | POST | 候选规则回测：`rule_id` 或 `rule_content` 至少一个，可选 `product_line`/`start_date`/`end_date`/`latest_only`/`sample_limit`；返回 `matched_before/after`、`eligibility_transitions`、`tier_transitions`、变化样例 |

- 错误：日期非法/`start_date>end_date`/参数越界/规则校验失败 → 400/`4001`；`rule_id` 不存在 → 404/`4040`。
- 回测只产出对比结论，不改规则库；改规则请走 M1-05 的 `profile.rule.update` 写操作网关。

## 接口：M1-10 批量任务与失败处理

前缀 `/api/zenan/batch`：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/jobs` | POST | 按条目 JSON 创建批量任务（`extract_source` / `evaluate_subject` / `generate_report`），`items` 1–1000 条，`run_async` 默认 true |
| `/jobs/excel` | POST | 上传 Excel/CSV，每行一条 `extract_source` 任务（异步） |
| `/jobs/files` | POST | 上传多个 pdf/docx/txt/md/xlsx/csv，每文件一条 `extract_source` 任务（异步） |
| `/jobs` | GET | 任务列表（`status` / `job_type` / `limit`≤100 / `offset`） |
| `/jobs/{job_id}` | GET | 轮询进度与条目状态（`include_items` 默认 true） |
| `/jobs/{job_id}/retry` | POST | 只重跑失败条目（可指定 `item_ids`），`attempts` 递增 |
| `/jobs/{job_id}/cancel` | POST | 取消未结束任务 |
| `/jobs/{job_id}/failed-items` | GET | 失败条目查看（`input_summary` 已脱敏） |
| `/jobs/{job_id}/failures/export` | GET | 失败清单 xlsx 下载（响应头 `X-Batch-Failed-Count`） |

- 任务状态：`pending / running / completed / partial_success / failed / cancelled`；条目状态 `pending / success / failed`。
- 每条独立异常隔离与独立事务，单条失败不拖垮整批；运行中重试 → 409/`4090`；已结束任务取消 → 400/`4001`。
- 边界：后台线程在服务进程内，重启后未完成的 `running` 任务不会自动续跑；任务历史无自动清理。批量接口现在与其他业务路由一样要求 `X-Session-Token`。

## 接口：M3-01 意向客户录入 / M3-02 查询 / M3-03 状态更新与历史

前缀 `/api/zenan/leads`：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `/intake/preview` | POST | 文本录入预览（只读）：抽取+字段映射+必填/重复校验，输出 `write_op.params`（`crm.lead.create`） |
| `/intake/voice/preview` | POST | 语音录入预览（multipart `file`）：Dify ASR 转写后同上，不持久化 |
| `/search` | GET / POST | 自然语言查询（手机号/姓名/状态/国家/mine/最近排序；规则解析打底，EX-07 只补缺失条件，权限服务端强制） |
| `` | GET | 条件列表查询（name/phone/owner_employee_id/status/intended_country/时间/keyword/mine/include_merged/分页） |
| `/{lead_id}` | GET | 线索详情（含 owner、profile 摘要、latest_report、follow_ups、status_history） |
| `/{lead_id}/history` | GET / POST | 状态历史（`crm.lead.create` 与 `crm.lead.update_status` 的已执行记录） |
| `/meta/fields` | GET | 画像字段顺序与学段字典 |

- 写操作（走 M3-12 网关）：录入用 `crm.lead.create`（params 见使用说明；姓名+手机号命中重复默认阻断，需显式 `allow_duplicate=true`；employee 只能把跟进人设为自己；risk=medium）；状态更新用 `crm.lead.update_status`（`new→contacting→qualified→signed`、任意非终态→lost；lost 必填 `lost_reason`；`qualified→signed`/`→lost` 为高风险必填业务理由；employee 只能操作本人线索）。
- 录入预览（`/intake/preview`、`/intake/voice/preview`）的抽取由规则 + EX-02 + EX-08（口语化/语音转写文本 → crm_lead 字段 + 置信度 + 缺失字段 + 追问问题）合并，字段优先级 显式 > EX-08 > EX-02；返回 `intake_llm`（mode/ok/model/error）、`intake_confidence`、`follow_up_questions`，EX-08 失败自动回退规则解析，仍只读、不写库。
- 可见范围服务端强制：admin/manager 全部；team_leader 同部门员工名下线索（无部门 4030）；employee 仅本人；student 不可查。
- 新建线索后网关会回填 `write_operation_log.target_id`，因此 `status_history` 中包含 `action=create`（`from_status=null→new`）。
- 详情/历史/列表响应中的手机号等仍经全局脱敏中间件；生成写操作预案时需使用原始明文，不要用响应中的掩码值。

其他接口：`GET /health` 是唯一公开接口，返回 `{"code":0,"message":"ok","data":{"status":"ok","service":"zenan_service","version":"0.1.0","audit_mode":"mock|junjie","audit_required":true,"auth_required":true,"...各模块":"enabled"}}`；其余所有业务接口都要求 `X-Session-Token`。认证开启时请求体/查询参数自报的 `operator_id`、`operator_role` 会被可信 identity 覆盖；合规审计日志查询的 `operator_id` 只作为被审计人筛选条件，调用人角色取登录 identity。

## 配置

配置来源：进程环境变量 > `backend/zenan_service/.env` > 仓库根 `.env` > 代码默认值（服务本地 `.env` 后读，先读到的生效；**密钥只进 `.env`，不提交**）。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ZENAN_PORT` | 8002 | 服务端口 |
| `ZENAN_AUTH_REQUIRED` | true | 业务接口强制 `X-Session-Token` 并绑定可信身份；仅隔离演示/旧单测可显式 false |
| `ZENAN_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | 逗号分隔 CORS 白名单，禁止 `*`（只接受 http/https 来源） |
| `ZENAN_JUNJIE_AUDIT_URL` | 空（回退 `JUNJIE_AUDIT_URL` 或 `http://127.0.0.1:8005/api/junjie/audit/check`） | 正式模式独立审计俊杰 M0-04 入口 |
| `ZENAN_JUNJIE_AUDIT_TOKEN` | 空（回退 `JUNJIE_AUDIT_TOKEN` 或 `AUDIT_SERVICE_TOKEN`） | 可选服务间凭证，非空时作为 `X-Audit-Token` 发给俊杰 M0-04；未配置时不发送，对端会阻断而不会放行 |
| `DB_DSN` / `MYSQL_*` | 空 / 127.0.0.1:3306 | MySQL 8.0 连接（与 lvqing 共用 `education_service`） |
| `ZENAN_DB_FALLBACK` | true | MySQL 不可用时降级本地 SQLite（仅自测；生产建议 false） |
| `ZENAN_DATA_DIR` | `backend/zenan_service/data` | 降级 SQLite 数据目录 |
| `MOCK_BASE_SERVICES` | true | true=隔离 Mock：审计固定 approved（`audit_model=mock-audit`，不发外部请求），共享鉴权使用内置 mock 账号；**认证仍默认开启**。false=正式调俊杰 M0-04，且需验证真实日志编号 |
| `DIFY_BASE_URL` | 空 | Dify 共享实例地址，带 `/v1`（不带会自动补） |
| `DIFY_BASE_URL` / `DIFY_API_KEY_ZENAN` / `ZENAN_AUDIT_APP_NAME` | 空 / 空 / EX-01_audit_review | 保留旧 Dify 审计兼容/回归；不是 `MOCK_BASE_SERVICES=false` 的正式路径 |
| `ZENAN_AUDIT_MODEL` | `deepseek-v4-flash` | 独立审计模型，必须与真实审计端实际模型一致，且不能与 `primary_model` 相同 |
| `ZENAN_AUDIT_TIMEOUT_SECONDS` | 20 | 审计请求超时（秒） |
| `ZENAN_AUDIT_CONFIDENCE_THRESHOLD` | 0.85 | approved 需要 `confidence >= 该值` |
| `ZENAN_AUDIT_PROMPT_VERSION` | `audit_system_v2` | 提示词版本，随响应返回（v2 增加 scope / 高风险业务理由 / 授权证据要求） |
| `ZENAN_AUDIT_PAYLOAD_MAX_CHARS` | 20000 | payload 脱敏后超过则截断（`data.truncated=true`） |
| `ZENAN_AUDIT_CONTEXT_MAX_CHARS` | 8000 | `retrieved_context` 截断长度 |
| `ZENAN_WRITE_CONFIRM_TTL_SECONDS` | 600 | 写操作预案确认令牌有效期（秒，最小 10） |
| `ZENAN_WRITE_COMPENSATE_WINDOW_MINUTES` | 1440 | 补偿/回滚时间窗口（分钟，最小 0） |
| `DIFY_API_KEY_ZENAN_EXTRACT` | 空 | 调 `EX-02_profile_extract` 的应用级 API Key（不回退审计 key） |
| `ZENAN_EXTRACT_APP_NAME` | `EX-02_profile_extract` | 抽取工作流名（展示/对照） |
| `ZENAN_EXTRACT_TIMEOUT_SECONDS` | 30 | Dify 抽取调用超时（秒） |
| `ZENAN_EXTRACT_MAX_CHARS` | 20000 | 送抽取的文本超过则截断（`meta.truncated=true` + warning） |
| `DIFY_API_KEY_ZENAN_ASR` | 空 | 调 Dify `/audio-to-text` 的 API Key（含 `MOCK_BASE_SERVICES=true` 时必须同时设 `false` 才启用真实调用） |
| `ZENAN_ASR_APP_NAME` | `dify-audio-to-text` | 仅作返回里 `asr_model` 标识；实际 STT 模型由 Dify 工作空间默认模型决定 |
| `ZENAN_ASR_TIMEOUT_SECONDS` | 60 | 语音转文字超时（秒） |
| `ZENAN_MAX_UPLOAD_BYTES` | 5242880 | 文件上传上限（字节，5MB） |
| `ZENAN_MAX_AUDIO_BYTES` | 10485760 | 音频上传上限（字节，10MB） |
| `DIFY_API_KEY_ZENAN_RULE_EDIT` | 空 | 调 `EX-04_rule_edit` 的 API Key（M1-05 规则修改草案） |
| `ZENAN_RULE_EDIT_APP_NAME` | `EX-04_rule_edit` | 规则修改工作流名（展示/对照） |
| `ZENAN_RULE_EDIT_TIMEOUT_SECONDS` | 30 | 规则修改 LLM 超时（秒，最小 1） |
| `DIFY_API_KEY_ZENAN_REPORT_POLISH` | 空 | 调 `EX-05_report_polish` 的 API Key（M1-06 报告润色；未配时回退模板理由） |
| `ZENAN_REPORT_POLISH_APP_NAME` | `EX-05_report_polish` | 报告润色工作流名（展示/对照） |
| `ZENAN_REPORT_POLISH_TIMEOUT_SECONDS` | 30 | 报告润色 LLM 超时（秒，最小 1） |
| `DIFY_API_KEY_ZENAN_REPORT_GENERATE` | 空 | 调 `EX-06_report_generate` 的 API Key（M1-06 报告叙述；未配/失败回退模板叙述） |
| `ZENAN_REPORT_GENERATE_APP_NAME` | `EX-06_report_generate` | 报告叙述工作流名 |
| `ZENAN_REPORT_GENERATE_TIMEOUT_SECONDS` | 30 | 报告叙述 LLM 超时（秒，最小 1） |
| `DIFY_API_KEY_ZENAN_LEAD_QUERY` | 空 | 调 `EX-07_lead_query_parse` 的 API Key（M3-02 查询补漏；未配/失败回退规则解析） |
| `ZENAN_LEAD_QUERY_APP_NAME` | `EX-07_lead_query_parse` | 查询解析工作流名 |
| `ZENAN_LEAD_QUERY_TIMEOUT_SECONDS` | 30 | 查询解析 LLM 超时（秒，最小 1） |
| `DIFY_API_KEY_ZENAN_LEAD_INTAKE` | 空 | 调 `EX-08_lead_intake` 的 API Key（M3-01 录入解析；未配/失败回退规则解析） |
| `ZENAN_LEAD_INTAKE_APP_NAME` | `EX-08_lead_intake` | 录入解析工作流名 |
| `ZENAN_LEAD_INTAKE_TIMEOUT_SECONDS` | 30 | 录入解析 LLM 超时（秒，最小 1） |
| `DIFY_API_KEY_ZENAN_PROFILE_DIMENSION` | 空 | 调 `EX-09_profile_dimension_judge` 的 API Key（M1-03 维度判断；未配/失败回退模板） |
| `ZENAN_PROFILE_DIMENSION_APP_NAME` | `EX-09_profile_dimension_judge` | 维度判断工作流名 |
| `ZENAN_PROFILE_DIMENSION_TIMEOUT_SECONDS` | 30 | 维度判断 LLM 超时（秒，最小 1） |

`backend/zenan_service/.env.example` 已列出完整模板。

## 启动

```powershell
# 仓库根目录
python -m uvicorn backend.zenan_service.main:app --host 127.0.0.1 --port 8002
# 或
cd backend\zenan_service; python main.py
```

## 验证

```powershell
# 1. 单测（含 EX-06~EX-09 LLM 增强通道与合流体检回归；以 pytest 实际输出为准）
python -m pytest backend\zenan_service\tests -q

# 2. 健康检查（Mock 模式下 audit_mode=mock）
Invoke-RestMethod http://127.0.0.1:8002/health

# 3. 审计接口（Mock 模式会返回 approved + audit_model=mock-audit；认证默认开启）
$headers = @{ "X-Session-Token" = "mock_admin" }
$body = @{
  module_name  = "M1_profile"
  operator_id  = 4
  action_type  = "db_write"
  target_table = "customer_profile"
  target_id    = 1
  primary_model = "qwen-plus"
  payload = @{ user_input = "联系我 13812345678"; before = @{status="new"}; after = @{status="active"}; request_id = "req-demo-1" }
} | ConvertTo-Json -Depth 5 -Compress
Invoke-RestMethod http://127.0.0.1:8002/api/zenan/audit/evaluate -Method Post -Headers $headers -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))

# 4. 写操作安全冒烟（本地 SQLite 自测 / MySQL 建表后）
python -m backend.zenan_service.scripts.seed_demo_lead
# 再用 preview → confirm 演练，完整命令见 docs/模块功能使用说明/M3-12_写操作安全机制_使用说明.md

# 5. M1-03 规则同步 + 画像评估（真实库需配好 .env）
python -m backend.zenan_service.scripts.sync_profile_rules
Invoke-RestMethod "http://127.0.0.1:8002/api/zenan/profile/rules?status=1"
# 证据/快照/写操作示例与字段口径见 docs/模块功能使用说明/M1-03_用户画像规则引擎_使用说明.md
# 机制与返回字段详解见 docs/模块功能使用说明/M1-03_画像证据与研判机制_详细说明.md
```

切正式环境：`MOCK_BASE_SERVICES=false` + 配好 `ZENAN_JUNJIE_AUDIT_URL`（或 `JUNJIE_AUDIT_URL`）和 `ZENAN_JUNJIE_AUDIT_TOKEN`（与俊杰服务端 `AUDIT_SERVICE_TOKEN` 相同），重启后 `/health` 应显示 `audit_mode=junjie`、`auth_required=true`。真实会话 token 来自俊勤 M0-05；不要用 Mock token 联调真实环境。**截至 2026-12-19，最新 `origin/dev`（91a6490）已合入俊杰 M0-04 `/api/junjie/audit/check`（`X-Audit-Token`，先写 pending 再写最终结论，仅 approved 放行）；本客户端已按实际实现核对并对齐其 schema 与响应。但本轮只做客户端契约与失败阻断测试，未连接真实运行的俊杰服务、真实 MySQL 或 Dify 做跨服务联调，不能声称真实跨服务验收通过。**

真实 MySQL：先在 `education_service` 执行 `sql/zenan_ddl.sql`，再执行 `sql/zenan_seed.sql`（幂等）；设置 `ZENAN_DB_FALLBACK=false`。DDL 只含增量建表/加索引，不含删表。修复已补基础表 `create_time` 与 `AUTO_INCREMENT`，但本轮未在真实 MySQL 实际验证；上线前必须实测/联合验收。

## 已知边界

- `audit_log_id` 由俊杰 M0-04 落库 `ai_audit_log` 后返回；本服务不直写该表。正式模式 approved 缺真实正整数 `audit_log_id`/非空 `audit_model` 或与请求模型同名，会强制 `pending` 阻断写库；写操作事务只回填自己的 `write_operation_log.audit_log_id`。Mock 不产生真实日志。本轮未连接真实俊杰服务做跨服务联调；已按合入最新 `origin/dev` 的实现核对契约，上线前仍须联合验收。
- 写操作网关已内置 Action：`crm_lead` 状态流转（`crm.lead.update_status`）、新建线索（`crm.lead.create`）、报告回写（`crm.lead.upsert_from_report`）、查重合并（`crm.lead.merge`）、`profile.field.update`、`profile.merge`、`profile.review.decide`、`profile.rule.update`；其他改库动作按 `services/write_actions.py` 的 `WriteAction` 协议新增并注册到 `ActionRegistry`（只写 Owner 自己的表）。plan 的 `scope` 字段会进指纹和审计 payload，新增动作必须如实声明受影响表。
- M1 阶段输入的文件/音频不落盘（不留 `file_url`），需要留档/回放后续再补；Excel/CSV 导入暂未做行级必填列校验与失败清单；PDF 仅支持文字版（不做 OCR）；LLM 抽取走 Dify EX-02 工作流（`dify/zenan/EX-02_profile_extract.yml`），已在本地真实 Dify 实例联调（模型 `deepseek-v4-flash`）；语音转写走 Dify 内置 `/audio-to-text`，依赖 Dify 工作空间已配置默认 STT 模型。
- M1-03 二期已交付：证据账本 `profile_evidence`、评估快照 `profile_eval_snapshot`、M1-02 自动写证据与缓存回写、`profile.field.update` / `profile.merge` 两个写操作、只读查询接口；M1-04 推荐已交付；历史快照/证据自动清理未做。
- M1-05 已交付：抽样复核、人工复核任务与结论、误判样本集、规则修改草案（EX-04）与 `profile.rule.update` 写操作；真实 Dify/MySQL 冒烟已通过（冒烟数据已清理，规则 v1.0.0 保持启用）。未做定时抽样、前端复核卡片、规则库回滚 UI。
- M1-06 已交付：报告生成/落库、16 列 Excel 导出、EX-05 润色与模板回退、`crm.lead.upsert_from_report` 回写动作；真实 Dify 下 EX-05 部分请求偶发 `invalid_output`（自动回退模板，重试即可）；未做前端报告页/确认卡片、Word/PDF 模板、润色自动重试、报告定时生成。
- M1-10 已交付：批量任务（`batch_job`/`batch_job_item`）、Excel/CSV 按行与文件按个的 `extract_source`、`evaluate_subject`、`generate_report`、后台线程执行、进度轮询、失败隔离、失败重试（`attempts` 留痕）、取消、失败清单 xlsx 导出；真实 MySQL + Dify 冒烟已通过（冒烟数据已清理）。未做前端进度/下载页、任务历史清理、跨进程调度与重启续跑、并发度配置。
- M1-04 已交付：产品目录（代码静态）与动态推荐接口；未做 RAG 产品问答（产品目录体量小，先用代码保证确定性）；推荐接口已接入全局登录态鉴权（合流修复），`external` 视角不返回内部维度权重/规则 id。
- M3-01/M3-02/M3-03 已交付：意向客户录入预览（文本/语音 + Dify EX-02/ASR）、`crm.lead.create` 写操作（重复默认阻断、跟进人权限、录入回执、`create` 状态历史）、条件列表/详情/字段字典、自然语言查询（规则解析）、角色可见范围（admin/manager 全部、team_leader 同部门、employee 本人）、`crm.lead.update_status` 状态机与完整状态历史；真实 MySQL + Dify 联调通过（冒烟数据已清理）。未做前端客户列表/确认卡片、聊天编排层工具封装、自然语言接 LLM。
- 单测在 SQLite 上验证；旧版本曾对部分 DDL/规则同步做过本地 MySQL 冒烟，不代表本分支新增审计/鉴权/SQL 修复已通过真实 MySQL 或多进程压测；本轮只有 SQLite 自动化验证与模拟俊杰客户端测试。
- 聊天意图识别、确认回合处理器、前端确认卡片不在本服务；LLM 只能调 `preview`，`confirm`/`cancel`/`compensate` 由编排层或管理员调用。
- 补偿不是无限制回滚：仅支持 Action 声明可逆的更新，要求窗口内、当前状态未漂移；insert/delete 等不在默认可逆范围。
- 敏感词表、注入模式、状态映射在 `services/audit_service.py`；Dify 侧提示词与规范化代码在 `dify/zenan/EX-01_audit_review.yml`，两处需保持一致。
- 审计载荷先脱敏再送 Dify，日志也不要记录未脱敏原文。
- 本地 `.env`、根 `.env` 示例默认 `MOCK_BASE_SERVICES=true`；真实联调环境配 `false` + 俊杰 M0-04 地址/模型（旧 Dify 审计仅为兼容回归）。俊杰 M0-04 接口已合入最新 `origin/dev`；正式模式请求失败、超时或凭证/配置不正确仍返回 `pending + code 5000`（不自动放行）。
- 测试在 SQLite 上覆盖了顺序、权限、状态冲突、审计门禁与补偿；未在真实 MySQL 上执行 DDL 与多进程并发压测。
- Python 3.10 已跑通（指南写 3.11+，语法未用 3.11 特性）。
