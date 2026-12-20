# M0-05 跨成员 Web 双端与企微并轨调试 —— 使用说明

> 版本：2026-12-20 初版
> 一句话：统一各成员在本地调试 Web 页面、微信端/企微入口、网关和后端服务的方式，减少合流时的接口、路径和文档冲突。

## 0. 现在是什么状态

- 已完成：俊钦分支提供 `/portal/`、`/workbench/`、`/arch/`、`/wechat_app/` 入口，统一网关保留 `/junqin_web/` 兼容入口。`dev_stack.py` 可按服务顺序启动本地后端、网关、可选调度器和俊杰 Web。
- 现在能跑：其他成员拉取包含自己服务的 `dev` 后，可以只配置本地 MySQL，使用 Mock 模式启动全栈并通过网关调试页面。没有 `local_config.json` 时，启动器默认使用根目录 `.env`，`MOCK_BASE_SERVICES` 缺省为 `true`。
- 还没做：各成员负责的真实 Dify、审计、通知和企微正式凭据联调仍需在各自环境完成。不要把私有配置提交到仓库。
- Mock 边界：Mock 只覆盖跨成员基础服务调用。业务页面、接口权限、响应结构和本成员数据库行为仍应按真实代码验收。

## 1. 文件在哪

| 内容 | 路径（相对仓库根） |
| --- | --- |
| 统一网关 | `backend/gateway/main.py` |
| 俊钦后端与启动器 | `backend/junqin_service/` |
| 俊钦官网入口 | `frontend/junqin_web/portal/` |
| 俊钦工作台入口 | `frontend/junqin_web/workbench/` |
| 架构页入口 | `frontend/junqin_web/arch/` |
| 微信端页面 | `frontend/wechat_app/` |
| 启动器 | `backend/junqin_service/scripts/dev_stack.py`、`backend/junqin_service/scripts/start_all_services.ps1` |
| 各成员使用说明 | `docs/模块功能使用说明/` |

各成员只能修改自己的后端、前端、Dify 和对应文档。网关属于共享底座，确需新增页面挂载或路由时先在 PR 描述中列出影响范围，并同步网关测试。

## 2. 怎么跑起来

### 2.1 最小本地路径

在仓库根目录准备 Python 3.11+、MySQL 8.0 和根目录私有 `.env`。至少填写数据库连接参数：

```dotenv
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=education_service
MYSQL_USER=<user>
MYSQL_PASSWORD=<password>
MOCK_BASE_SERVICES=true
```

没有私有 `local_config.json` 时，直接启动全部核心服务：

```powershell
python backend/junqin_service/scripts/dev_stack.py start --foreground --mock
```

也可以使用 PowerShell 包装器：

```powershell
backend\junqin_service\scripts\start_all_services.ps1 -Foreground -Mock
```

页面入口通过网关访问：

```text
http://127.0.0.1:8000/portal/
http://127.0.0.1:8000/workbench/
http://127.0.0.1:8000/arch/
http://127.0.0.1:8000/wechat_app/
```

预期结果是页面返回 200，`GET /health` 返回 `code=0`。启动器摘要会显示服务健康状态和实际启用的 Mock 模式。

### 2.2 可选启动方式

```powershell
# 使用真实跨服务调用
python backend/junqin_service/scripts/dev_stack.py start --foreground --no-mock

# 只启动指定服务
python backend/junqin_service/scripts/dev_stack.py start --services junqin gateway --foreground --mock

# 开启后台调度器和俊杰 Web
python backend/junqin_service/scripts/dev_stack.py start --foreground --mock --with-schedulers --with-junjie-web

# 查看、停止和查看日志
python backend/junqin_service/scripts/dev_stack.py status
python backend/junqin_service/scripts/dev_stack.py logs --services gateway junqin
python backend/junqin_service/scripts/dev_stack.py stop
```

若仓库根目录存在 `local_config.json`，未显式传入 `--mock` 或 `--no-mock` 时默认关闭 Mock。没有 `CVM_SSH_TARGET` 时启动器保持纯本地模式，不需要为 CVM 配置额外参数。

## 3. 怎么用

### 3.1 页面调试入口

| 页面 | 用途 | 调试重点 |
| --- | --- | --- |
| `/portal/` | 官网、访客和潜客咨询 | 登录、报名卡、客服上下文、跨窗口记忆 |
| `/workbench/` | 学生与员工工作台 | 身份可见菜单、权限按钮、业务确认卡 |
| `/arch/` | 系统架构与链路说明 | 入口链接、服务端口、Dify 画布链接 |
| `/wechat_app/` | 微信端模拟器和 H5 | 菜单、OAuth 模拟、请假、投诉、材料上传 |

所有页面优先通过网关打开。页面直接使用 `file://` 或单独端口打开时，可能失去同源 Cookie、相对 API 路径和网关统一错误响应。

### 3.2 接口约定

- API 统一使用 `/api/<member>/*`，例如 `/api/junqin/portal/chat`。
- 成功响应保持 `{"code": 0, "message": "ok", "data": ...}`。
- 页面只展示当前身份允许的菜单、模块和按钮。后端仍必须复核身份和行级权限。
- 跨成员审计、通知和鉴权调用在本地 Mock 模式下打印 `[MOCK]`，联调模式下通过各自服务地址调用。

### 3.3 企微调试

本地没有企微凭据时保持 `WECOM_ENABLED=false`，使用微信端模拟器或页面内的本地演示入口。配置真实企微时，在根目录私有 `.env` 填写占位配置，并通过网关入口验证：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/junqin/wecom/mode
Invoke-RestMethod http://127.0.0.1:8000/health
```

真实企微回调地址、代理令牌和外部服务密钥只写在个人私有配置中。测试日志、截图和 PR 描述中使用 `<user>`、`<token>`、`<host>` 等占位符。

## 4. 接真实环境

1. 先用 `--mock` 完成页面、接口路径、响应结构和权限按钮验收。
2. 再在本地 `.env` 配置目标成员所需的 Dify、审计、通知或企微参数。
3. 使用 `--no-mock` 重启，逐项检查服务 `/health`、网关 `/health` 和页面关键流程。
4. 企微回调只使用受控测试应用。公网入口、代理令牌、企业密钥和 SSH 目标不得进入代码、文档示例或终端截图。
5. 真实配置切换后，至少回归一条成功路径和一条失败路径，并记录实际使用的 Mock 边界。

## 5. 业务代码怎么调用

页面调用统一网关的相对路径：

```js
const response = await fetch('/api/junqin/portal/chat', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ query: '请介绍英国项目' }),
})
const result = await response.json()
if (result.code !== 0) throw new Error(result.message)
```

成员前端只调用自己负责的业务 API，跨成员能力通过约定的服务接口调用。不要在前端直接访问其他成员数据库，也不要把跨组密钥写入 JavaScript。

## 6. 常见问题

| 现象 | 原因 | 解决 |
| --- | --- | --- |
| 启动器找不到私有配置 | 本地没有 `local_config.json` | 使用根目录 `.env`，默认 `MOCK_BASE_SERVICES=true` |
| 启动后跨服务返回 503 | 使用了 `--no-mock`，但依赖服务或密钥未配置 | 先改用 `--mock`，或补齐对应服务的真实配置 |
| 页面 404 | 网关未重启，或页面挂载尚未合入当前分支 | 检查网关日志、重启网关，并确认页面目录已拉取 |
| 页面接口跨域或 Cookie 丢失 | 直接打开静态文件或绕过网关 | 使用 `http://127.0.0.1:8000/...` 入口 |
| 企微模式显示未配置 | `WECOM_ENABLED=false` 或必需变量留空 | 本地模拟继续使用 Mock。真实联调时补齐私有 `.env` 并重启 |
| 只有自己机器能启动 | 依赖了 `.agent/` 下的私有文件或本机绝对路径 | 改为根 `.env`、仓库相对路径和公开占位符 |
| 合并后网关测试冲突 | 多个分支都编辑了网关挂载或入口断言 | 先拉取最新 `dev`，保留全部入口，再运行网关测试 |

## 7. 行为边界

- 已实现：统一网关入口、相对 API 调用、本地 Mock 启动、可选真实跨服务调用、页面与服务健康检查。
- 未实现：本指南不替各成员完成真实 Dify、审计、通知或企微凭据配置，也不替代各成员业务使用说明。
- 安全边界：密钥、密码、代理令牌、SSH 目标和公网地址只能留在私有环境变量或本机 SSH 配置中。
- 权限边界：前端隐藏入口只改善使用体验，后端鉴权和行级权限必须保留。
- 修改边界：成员只修改自己的目录。共享网关变更应保持向后兼容，并补充网关测试和合并说明。

## 8. 验收清单

- [ ] 根目录 `.env` 已配置 MySQL，未提交私有凭据。
- [ ] `dev_stack.py start --foreground --mock` 可启动所需服务。
- [ ] `/portal/`、`/workbench/`、`/arch/`、`/wechat_app/` 可通过网关访问。
- [ ] 页面 API 使用 `/api/<member>/*`，响应结构符合统一约定。
- [ ] 访客、学生和员工分别验证了可见菜单及关键按钮。
- [ ] Mock 模式下跨成员依赖不返回无依据的 503。
- [ ] 真实模式下至少完成一条成功路径和一条失败路径。
- [ ] 企微模拟入口或真实回调完成一次验收，日志已脱敏。
- [ ] 本成员代码、测试和使用说明已在自己的 PR 中列出。
- [ ] 合并前已拉取最新 `dev`，并检查网关入口和文档冲突。

## 9. 改动后如何回归

在仓库根目录执行：

```powershell
python -m ruff check backend/junqin_service backend/gateway
python -m pytest backend/junqin_service/tests/test_gateway.py -q
node --check frontend/junqin_web/portal/app.js
node --check frontend/junqin_web/workbench/app.js
node --test frontend/junqin_web/portal/tests/*.test.mjs
```

改动网关挂载、页面入口或服务启动参数后必须重跑网关测试和启动器单测：

```powershell
python -m pytest backend/junqin_service/tests/test_dev_stack.py backend/junqin_service/tests/test_gateway.py -q
$tokens = $null
$errors = $null
[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path 'backend/junqin_service/scripts/start_all_services.ps1').Path, [ref]$tokens, [ref]$errors) | Out-Null
if ($errors.Count) { throw $errors }
```

提交 PR 前执行 `git fetch origin`、`git rebase origin/dev` 或按团队约定合并最新 `dev`，再检查 `git diff --check`。提交说明列出页面入口、接口路径、Mock 边界、测试命令和文档路径，方便其他 Agent 无缝接续。
