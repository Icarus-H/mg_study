# zenan 合流联调修复 —— 使用说明

> 版本：2026-12-19（针对 `2026-12-19-teammate-ai-fix-guide.md` 中归属杨泽楠的意见，只改个人目录）
> 一句话：本轮不新增业务玩法，而是让 zenan 服务从“本地 Mock 单人可跑”达到团队联调要求：接口默认验登录态、可信身份覆盖自报身份、正式审计改走俊杰 M0-04 且不许自写审计表、CORS 白名单、MySQL 增量建表与幂等 seed 可执行。

## 0. 现在是什么状态

- 已完成：全局 `X-Session-Token` 登录保护、M0-05 身份绑定（含合规“筛选被审计人”不被误当调用人）、正式模式俊杰 M0-04 审计客户端、approved 真实留痕/独立模型校验、CORS 白名单、`sql/zenan_ddl.sql` 基础表 `create_time`/`AUTO_INCREMENT` 修正、`sql/zenan_seed.sql` 幂等 seed 抽离、相关旧测试适配及新回归测试、EX-01/M3-12 等使用说明更新。
- 现在能跑：默认 `MOCK_BASE_SERVICES=true` 且 `ZENAN_AUTH_REQUIRED=true` 下用 `mock_admin` 等演示 token 走 Mock 单测/SQLite；正式模式已接入俊勤 M0-05 会话契约与俊杰 M0-04 客户端，但真实对端未联调。
- 还没做：本轮没有连接真实运行的俊杰 M0-04、俊勤 M0-05 或真实 MySQL 8.0 实例联调，未声称跨服务/真库验收通过；上线前必须按 §8 实测。最新 `origin/dev`（91a6490）已合入俊杰 M0-04 `/api/junjie/audit/check`，本客户端已按其实际实现核对请求 schema、`X-Audit-Token` 凭证及 403 `pending`/`rejected` 响应；仍需真实跨服务联合验证。没有修改 `backend/shared/`、其他成员目录、`docs/db_init.sql`。
- Mock 边界：`MOCK_BASE_SERVICES=true` 固定 `approved`/`mock-audit`、无真实日志编号；`ZENAN_AUTH_REQUIRED=false` 仅供隔离演示/旧单测。二者不得用于生产。

## 1. 文件在哪

| 内容 | 路径（相对仓库根） |
| --- | --- |
| 全局鉴权/身份绑定 | `backend/zenan_service/auth.py`、`main.py`、`errors.py` |
| 全部业务路由 | `backend/zenan_service/routers/*.py`（身份字段改为从登录态绑定，写入/查询不再信任自报角色） |
| 俊杰审计客户端/编排 | `backend/zenan_service/services/junjie_audit_client.py`、`audit_service.py`、`audit_dify_client.py` |
| 配置/环境模板 | `backend/zenan_service/config.py`、`backend/zenan_service/.env.example` |
| 写操作与线索等 | `backend/zenan_service/services/write_ops_service.py`、`crm_actions.py` 等已改为绑定 operator；路由仍可接收旧字段但认证开启时覆盖 |
| DDL/seed | `sql/zenan_ddl.sql`、`sql/zenan_seed.sql`（不再把种子 INSERT 混在 DDL） |
| 新回归测试 | `backend/zenan_service/tests/test_auth.py`、`test_junjie_audit_client.py`，以及更新后的 `test_audit.py`、`test_write_ops.py` 等 |
| 使用说明 | `docs/模块功能使用说明/EX-01_独立模型审计_使用说明.md`、`M3-12_写操作安全机制_使用说明.md`、本文件 |

## 2. 怎么跑起来

以下都在仓库根目录（PowerShell，Python 3.10+）：

```powershell
python -m pip install -r backend\zenan_service\requirements.txt
$env:MOCK_BASE_SERVICES = "true"
$env:ZENAN_AUTH_REQUIRED = "true"
$env:DB_DSN = "sqlite:///backend/zenan_service/data/zenan_review_demo.db"
$env:ZENAN_DATA_DIR = "backend/zenan_service/data"
python -m uvicorn backend.zenan_service.main:app --host 127.0.0.1 --port 8002
```

本地 Mock token 与可信身份：`mock_admin`→user_id 1/admin；`mock_manager`→2/manager；`mock_teacher`→3/team_leader；`mock_employee`→4/employee；`mock_student`→5/student。它们仅用于 mock 共享鉴权，不是生产凭证。

```powershell
$h = @{ "X-Session-Token" = "mock_admin" }
Invoke-RestMethod http://127.0.0.1:8002/health                     # 公开，audit_mode=mock、auth_required=true
Invoke-RestMethod http://127.0.0.1:8002/api/zenan/leads/meta/fields -Headers $h
# 不带 token → HTTP 401 / code 4010
Invoke-RestMethod http://127.0.0.1:8002/api/zenan/leads/meta/fields
```

## 3. 怎么用

### 3.1 登录态与身份

- 所有 `/api/zenan/*` 业务接口（包括 read-only 查询、`/catalog`、批量任务、合规、统计、报告、抽取等）必须带 `X-Session-Token`；只有 `/health` 公开。
- 服务把 token 交给共享 M0-05 `verify_context`（Mock 模式用内置 mock 用户）；认证开启时用返回的 `identity.user_id` / `role_code` 覆盖请求里的 `operator_id` / `operator_role` / `granted_by` / `created_by` 等自报字段，并在 `request.state.actor` 保存可信 actor。
- 特别说明：`GET /api/zenan/compliance/access-logs` 的 `operator_id` 是**被审计人筛选条件**，调用人角色来自登录态，不能靠 query 的 `operator_role` 提权；不传 `operator_id` 时按登录角色看自己的可查范围。
- 权限不足按模块既有业务矩阵返回 403/4030；可信身份字段缺失/角色无效也为 4030；共享鉴权不可用 503/5030。

```powershell
# 用员工 token 自称 manager/admin 也无效
Invoke-RestMethod http://127.0.0.1:8002/api/zenan/write-ops/preview -Method Post `
  -Headers @{ "X-Session-Token" = "mock_employee" } -ContentType "application/json; charset=utf-8" `
  -Body ([Text.Encoding]::UTF8.GetBytes('{"action_id":"crm.lead.update_status","params":{"lead_id":1,"target_status":"contacting"},"conversation_id":"c","turn_id":"t","operator_id":999,"operator_role":"admin"}'))
```

身份仅用于服务端授权；即使 `MOCK_BASE_SERVICES=true`，认证也仍默认开启。需要临时关闭只能显式 `ZENAN_AUTH_REQUIRED=false`（仅本地旧演示/旧单测），不要部署到共享环境。

### 3.2 正式独立审计

正式路径 `MOCK_BASE_SERVICES=false` 调俊杰 `POST /api/junjie/audit/check`（不是 Dify，也不再写 `ai_audit_log`）。zenan 只构造契约事件发过去并把俊杰返回的 `audit_log_id`、`audit_model` 回填到写操作记录。approved 必须同时满足：正整数 `audit_log_id`、非空真实 `audit_model`、且不同于主模型；缺一项转 `pending`/5000，不写业务表。详见 [EX-01 使用说明](EX-01_独立模型审计_使用说明.md) 与 [M3-12 使用说明](M3-12_写操作安全机制_使用说明.md)。

### 3.3 错误返回速查

| 情况 | HTTP / code | 怎么读 |
| --- | --- | --- |
| 没带/失效登录 token | 401 / 4010 | 登录后带 `X-Session-Token` |
| token 有效但无权/身份缺字段 | 403 / 4030 | 换有权限账号，别伪造 body/query |
| 共享鉴权服务异常 | 503 / 5030 | 查 M0-05 verify-context 或本地 Mock 配置 |
| 正式审计服务不可用/超时/未配 | 审计返回 200 / 5000，`pending`；写 confirm 503 / 5000，`pending_audit` | 不写库；查俊杰地址与模型配置 |
| 正式 approved 但缺真实 log id/model | 同上，pending | 查俊杰是否真实写审计日志；zenan 不补造编号 |
| 模型同名/注入/驳回 | 200 / 4003，`rejected` | 看 `audit_reason`/`violations`，修后重试 |
| CORS 来源拒绝 | 浏览器报跨域，无业务响应 | 配置 `ZENAN_CORS_ORIGINS` 精确来源 |
| SQL 缺列/重复 seed | 初始化报错 | 先跑 DDL 再 seed；只用 MySQL 8 支持语法 |

## 4. 接真实环境

在 `backend/zenan_service/.env` 或部署环境（不提交密钥）：

```env
MOCK_BASE_SERVICES=false
ZENAN_AUTH_REQUIRED=true
ZENAN_CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
DB_DSN=mysql+pymysql://<user>:<password>@127.0.0.1:3306/education_service?charset=utf8mb4
ZENAN_DB_FALLBACK=false
ZENAN_JUNJIE_AUDIT_URL=http://127.0.0.1:8005/api/junjie/audit/check
ZENAN_JUNJIE_AUDIT_TOKEN=<与俊杰服务端 AUDIT_SERVICE_TOKEN 相同的值>
ZENAN_AUDIT_MODEL=deepseek-v4-flash
```

`ZENAN_JUNJIE_AUDIT_URL` 最高优先；未配则 `JUNJIE_AUDIT_URL` 或 `http://127.0.0.1:8005/api/junjie/audit/check`。服务间凭证优先级 `ZENAN_JUNJIE_AUDIT_TOKEN` > `JUNJIE_AUDIT_TOKEN` > `AUDIT_SERVICE_TOKEN`，非空时发送 `X-Audit-Token`；未配时不发头，俊杰会以 403/4003 阻断，不会放行。最新 `origin/dev`（91a6490）已包含俊杰 M0-04 `/api/junjie/audit/check`（要求该凭证，并需在俊杰服务端配置 `AUDIT_SERVICE_TOKEN` 与 `AUDIT_DIFY_*`），zenan 客户端已按其实际 schema 核对并保留 403 的 pending/rejected 语义；本轮未连接真实运行实例联调。`X-Session-Token` 来自俊勤 M0-05 登录，不是服务间凭证，也不是服务间明文共享的 `operator_id`。

MySQL：使用 MySQL 8.0 客户端，在 `education_service` 库依次执行 `sql/zenan_ddl.sql`、`sql/zenan_seed.sql`。DDL 为增量 `CREATE TABLE IF NOT EXISTS` 与增量索引（无删表、无物理外键）；seed 使用 `INSERT IGNORE`，重复执行不重复。DDL 基础表已补 `create_time` 和 `AUTO_INCREMENT`，但**本轮未在真实 MySQL 实跑**，上线前必须核对输出（见 §8）。

重启后 `/health` 应为 `audit_mode=junjie`、`auth_required=true`，带真实 M0-05 token 执行正常业务；停掉俊杰再 confirm 应 `pending_audit` 且 DB 未变。

## 5. 业务代码怎么调用

```python
import httpx

BASE = "http://127.0.0.1:8002"

def preview_as_user(token: str, payload: dict) -> dict:
    r = httpx.post(f"{BASE}/api/zenan/write-ops/preview",
                   headers={"X-Session-Token": token},   # 始终用真实登录 token
                   json=payload, timeout=30)
    r.raise_for_status()
    return r.json()

# 浏览器/前端（非本仓库本轮范围）需带 X-Session-Token；跨域时必须来自 ZENAN_CORS_ORIGINS 白名单。
# 业务服务端不要从 req.body/query 里信任 operator_role/operator_id 做授权；授权结果看服务端，或读本服务返回状态。
```

服务端 handler 开发约定：通过 `auth.bind_identity` 绑定身份，不要自己相信请求体角色；as_text=True 用于 sources/extraction 的 string 操作人；写操作使用可信 operator 构造 action。只写 zenan owner 表；不直接写 `ai_audit_log`、不改 `backend/shared/`。

## 6. 常见问题

| 现象 | 原因 | 解决 |
| --- | --- | --- |
| 本地所有接口 4010 | 默认开启认证但请求没带 token | 加 `-Headers @{ "X-Session-Token" = "mock_admin" }`（Mock）或真实 M0-05 token |
| Mock 下用 `mock_admin` 却 operator_id 不是请求体里的值 | 认证开启后身份以可信 identity 为准 | 设计如此，前端/调用方按登录人；测试用 token 对应的 mock id/role |
| CORS 配置了还失败 | Origin 有尾斜杠/端口不一致，或逗号有空格等 | 用完整精确 origin（scheme+host+port），逗号分隔；不要 `*`；重启后核对 |
| `/health` 还是 `audit_mode=mock` | 没设 `MOCK_BASE_SERVICES=false` 或没重启 | 改 `.env`，重启，检查进程 env 优先级 |
| 正式审计 pending `AUDIT_LLM_UNAVAILABLE` | 俊杰地址误/未启/超时/返回异常 | 查 URL、M0-04 服务、超时和响应 |
| 正式审计 pending `AUDIT_LOG_MISSING` | 俊杰 approved 没返回真实正整数 log id/模型，或与主模型同名 | 查俊杰落库/契约，禁止 zenan 本地生成编号 |
| `ZENAN_AUTH_REQUIRED=false` 后运行 | 这是关闭保护的演示开关 | 只限本地，不用于共享/生产 |
| 重复执行 `sql/zenan_seed.sql` 报主键冲突 | 用旧版（seed 还在 DDL 里或手改过） | 更新本分支 DDL/seed；先 DDL 后 seed；不要混合使用旧 SQL |

## 7. 安全与行为边界

- 已实现：所有业务路由统一依赖登录态；身份字段在认证开启时以 identity 覆盖；错误统一 `code` 风格（4010/4030/5030）。CORS 不再 wildcard，默认只允许本地常用来源，可通过 env 精确扩展。
- 已实现：正式审计不直连 Dify、不写 `ai_audit_log`；俊杰返回 approved 需有真实留痕与独立模型才放行。Mock 固定通过且无日志编号，仅本地。
- 未实现/未验证：真实 M0-05、真实运行的 M0-04（最新 `origin/dev` 已有其代码，本轮仅核对契约与单测，未真实跨服务联调）、真实 MySQL 8、多个实例并发压测、旧 Dify 审计作为正式路径。旧 `DifyAuditClient`/DSL 保留兼容回归，不等于生产审计路径。
- 不改公共边界：`backend/shared/`、`backend/junjie_service/`、`docs/db_init.sql` 均未修改；只改 zenan 目录与其 SQL/使用说明。`backend/zenan_service/README.md` 中可能有早期历史的 Dify/无鉴权描述，以本文件和 EX-01/M3-12 最新说明为准。

## 8. 验收清单

- [ ] `python -m pytest backend/zenan_service/tests -q` 全部通过（合入最新 feat/zenan 与 origin/dev 后为 228 项，实际以运行输出为准）。
- [ ] 无 token 调业务→401/4010；有 mock token 调只读→200；伪造 operator_id/role 被忽略。
- [ ] `/health` 公开；其他业务（含 compliance access-logs、批量任务）全受保护；合规筛选被审计人不会被误绑定成调用人。
- [ ] 正式模式调俊杰路径；approved 缺 log id/模型→pending，不写库；不可用/超时→pending，不写库；4003→rejected。
- [ ] CORS 预检只回显白名单来源，不再 `*`；默认允许 localhost/127.0.0.1 常用端口。
- [ ] `sql/zenan_ddl.sql` 无种子 INSERT，基础表 `create_time DEFAULT CURRENT_TIMESTAMP` 与 `AUTO_INCREMENT` 正确；`sql/zenan_seed.sql` 连跑两次无重复。
- [ ] 真实 MySQL 8.0 执行 DDL+seed 两次、真实 M0-05 token 和真实俊杰 M0-04 联调均完成（**本轮未实测**）。

## 9. 改动后如何回归

```powershell
python -m pytest backend\zenan_service\tests -q
python -m compileall -q backend\zenan_service
git diff --check
```

改 `auth.py`/`main.py`/`config.py`/任何 `routers/*` 或 `schemas/*` 后重跑全量并检查新增身份字段的默认值与覆盖；改审计客户端/服务后跑 `test_audit.py`、`test_junjie_audit_client.py`、`test_write_ops.py`；改 DDL/seed 后必须在真实 MySQL 8.0 重跑建表两次/seed 两次并检查 `SHOW CREATE TABLE` 与重复 count。接口字段、错误码或配置变化必须同步更新本目录使用说明。
