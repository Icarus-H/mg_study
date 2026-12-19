# 远帆留学服务 Demo

[网页工作台](http://127.0.0.1:8000/junqin_web/) · [公众号模拟器](http://127.0.0.1:8000/wechat_app/) · [H5 请假中心](http://127.0.0.1:8000/wechat_app/h5/?view=leave) · [接口文档](http://127.0.0.1:8001/docs) · [Dify 导入步骤](../../dify/junqin/README.md)

## 本地启动

使用 Python 3.11+ 和 MySQL 8.0。在本目录打开 PowerShell，使用已有虚拟环境或新建一个。

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt -r ../gateway/requirements.txt
```

根目录本地 `.env` 优先，兼容本目录 `.env`。数据库使用 `MYSQL_HOST/PORT/DATABASE/USER/PASSWORD`，兼容 `DB_HOST/PORT/NAME/USER/PASSWORD`。启用本机演示时设置 `DEMO_ENABLED=true`、`DEMO_PASSWORD` 和六位 `SMS_TEST_CODE`。请勿将快捷登录和固定验证码暴露在公网。

```powershell
.venv/Scripts/python.exe init_db.py
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m uvicorn main:app --reload --port 8001
# 在本目录另开终端启动网关
.venv/Scripts/python.exe ../gateway/main.py
```

- 初始化空库依次执行 `docs/db_init.sql`、`docs/db_seed.sql`、`sql/01_junqin_patch.sql`、`sql/02_junqin_seed.sql`。已有完整基线且有用户时仅执行增量。脚本需要 DDL、创建过程及读写权限。设置了 `DEMO_PASSWORD` 会同步七个团队演示账号的密码哈希。仅用于本地开发，`--rebuild` 会清空本机 `education_service`，执行前请备份。
- 35 张团队表加 5 张本地表，其中 `student_activation_code` 保存一次性绑定码及学籍关联信息。独立重放两份增量 SQL 会保留业务进度、密码和通道配置。测试使用随机创建的 `jq_test_*` 临时库，结束后移除。按团队规范单独验收增量时，另有根目录 `sql/junqin_ddl.sql` 与 `sql/junqin_seed.sql`，各功能模块 0–9 章节操作说明见 [模块功能使用说明目录](../../docs/模块功能使用说明/)。
- 快捷身份为张明宇 `stu_zhangmingyu`、陈顾问 `sales_chen`、林班主任 `teacher_lin`、张经理 `manager_zhang`、系统管理员 `admin`。另可用 `stu_lixinyi`、`stu_wanghaoyu` 登录。验证码 5 分钟内一次有效，业务请求使用 `X-Session-Token`。
- `GET /api/junqin/auth/options` 仅公开演示开关。`POST /api/junqin/auth/verify-context` 供[共享客户端](../shared/README.md)校验身份与动作。学生摘要仅含最近更新的申请阶段和未来七天未完成的个人及通用截止事项数。`include_profile=false` 可跳过摘要查询。
- 本地助手按登录会话暂存后续查询主题，回复「继续」查询下一项，回复「取消」清除本地队列和聊天预览。队列存于单进程内存，重启后清空。
- `GET /health` 检查本服务，网关同路径聚合六个上游。业务路径为 `/api/junqin/*`，JSON 返回 `{code,message,data}`，成功码 0，输入或状态错误 4001，鉴权或审计驳回 4003，服务异常 5000。微信验签和回执按平台协议返回纯文本，OAuth 成功后重定向。

## 答辩演示顺序

1. 张明宇提交一张请假单。林班主任从「学生业务综管」审批，或向助手输入「同意请假 #单号」再单独发送「确认」（已接远程 Dify 走员工工作流，未配置聊天密钥时自动走本地规则降级）。张明宇从铃铛或公众号消息查看结果并销假。待审单另可撤销。
2. 张明宇提交签证问题、预览分类并补充材料。林班主任接单、回填方案、结案。张明宇可在解决或结案后评价一次。列表的摘要来源区分 Dify 和本地规则。
3. 林班主任录入成绩，修改时填写原因。确认卡与当前会话、记录、版本和修改内容绑定，5 分钟内仅最新预览有效。审批和改分可在 `ai_audit_log` 查到审计记录。
4. 管理员打开「系统集成」，点「立即扫库」。林班主任从铃铛查看「我的待办」。已处理的业务自动结束待办。默认 300 秒扫描一次，冷却期 60 分钟。若自动扫描已先行提醒，再次手动扫描显示 0 属于预期。设置 `SCAN_INTERVAL=0` 可仅保留手动扫描。第二次超期催办转交同部门负责人，无负责人时由管理员接收。
5. 将 OA 调为「模拟报错」，触发同步或审批通过一张新假单。首次调用和三次退避重试均失败后出现差异。恢复正常再点「对账补偿」，同一条流水显示成功、已匹配。创建业务可传 `idempotency_key`，同一身份和类型的重复请求返回原记录。手动同步的重复键按通道去重。

## 接口与接入约定

- 六种身份按数据库复核。官网注册仅授予 `prospect`，请按 `role_code` 判断学籍权限。官网、工作台登录分别传 `portal_scope=portal`、`portal_scope=workbench`。注册、转正与对话示例见 [M0-05 使用说明](../../docs/模块功能使用说明/M0-05_系统集成适配层_使用说明.md) 第 3.2 节。
- 学生仅本人，班主任按名下学生或指派记录，普通员工仅指派工单，部门经理按班主任所在组织查看并处理二级升级工单。管理员可管理全部记录。学生端新申请须以学生本人提交。改分仅开放给班主任和管理员。
- `MOCK_BASE_SERVICES=true` 时打印 `[MOCK]`，本地规则审计写入 `ai_audit_log`，通知写入 `notification_log`，扫库维护 `todo_item`。微信、短信和邮件通过适配器投递。未设置该变量时兼容旧开关 `INTEGRATION_DEPENDENCY_MODE`。
- `MOCK_BASE_SERVICES=false` 时调用 `junjie:8005/api/junjie/audit/check`，要求独立模型批准并提供日志编号。未获批准时中止写入。通知在业务提交后由后台线程通过 `wenhao:8004/api/wenhao/notify/send` 投递，携带幂等键。可通过 `AUDIT_URL`、`NOTIFICATION_URL` 指定地址。联调模式不直接写上述三张团队表。
- `GET /api/junqin/integration/logs` 可查每次同步。外部 CRM、教务、OA 可在连接器表配置 `mode=REMOTE_HTTP` 和 `base_url`。使用 `auth_type=bearer` 时，在本机 `CONNECTOR_TOKENS` 中以 JSON 对象按通道编码提供令牌。默认使用模拟通道。
- 见 [Dify 导入指南](../../dify/junqin/README.md)。对话和摘要缺少配置时使用本地逻辑。远端调用超时后请先核对记录，避免重复提交。可通过 `AUDIT_MOCK_USE_DIFY` 和 `DIFY_AUDIT_API_KEY` 接入独立审计工作流，输入 `content`，输出 `decision`。
- 微信测试号需将 `WECHAT_MODE` 改为 `WECHAT_SANDBOX`，在本机填写 `WECHAT_APP_ID`、`WECHAT_APP_SECRET`、`WECHAT_TOKEN` 和 HTTPS 站点根地址 `WECHAT_PUBLIC_URL`。验签地址为 `/api/junqin/wechat/callback`。从公众号模拟器的账号菜单发起 OAuth，回调为 `/api/junqin/wechat/oauth/callback`。模板消息使用 `WECHAT_TEMPLATE_ID` 及字段 `title`、`content`，无模板时走客服文本。H5 菜单可指向 `/wechat_app/h5/?view=leave`、`?view=feedback` 或 `?view=scores`，通知附加 `&id=记录编号`。本地模拟无需微信配置。

## 企业微信自建应用与腾讯云 CVM

适用于未认证企业的受控演示。先在管理后台确认本企业可用的自建应用、接收消息、可信 IP 和微信插件功能，把演示成员加入应用可见范围。企微 App 与个人微信插件共用成员 UserID，个人微信侧需先按企业设置关联插件。实际收件能力以账号权限和设备实测为准。

**先隔离演示环境。** 新版站点仅把 `/api/junqin/wecom/`、`/wechat_app/h5/`、`/junqin_web/assets/` 转至隧道。旧站点须重新部署脚本，先确认 `/`、`/junqin_web/` 均返回 404 再打开隧道。H5 的登录、请假、工单等其他 API 在该公网入口也会返回 404，完整业务演示请走可信网络。仅在访问受限的独立演示库开启 `DEMO_ENABLED`，否则任何能使用应用的成员都可切换到管理员。固定公网 IP 受控演示主路径采用 HTTP 反代（`/qyapi/` 由 `X-Proxy-Token` 鉴权）；若面向更广网络或使用真实凭据，建议按后文可选生产加固方案在公网入口限制可访问路径、关闭快捷登录与固定验证码、配置 HTTPS 或以 SSH 加密转发 `/qyapi/`。

### 1. 在 CVM 安装反代

将 [setup_cvm_wecom_proxy.sh](scripts/setup_cvm_wecom_proxy.sh) 以 LF 换行复制到 Ubuntu/Debian 主机。准备独立随机代理令牌，保存在本地私有配置中。以下命令从终端隐式读取同一令牌，不把值写入历史。

```bash
read -rsp 'Proxy token: ' PROXY_TOKEN && echo
export PROXY_TOKEN
sudo --preserve-env=PROXY_TOKEN bash setup_cvm_wecom_proxy.sh
unset PROXY_TOKEN
curl -fsS http://127.0.0.1/proxy-health
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1/qyapi/cgi-bin/gettoken
```

预期依次得到 `ok` 和 `403`。默认 `LISTEN_PORT=80`、`TUNNEL_PORT=18000`，可将两项一并导出并加入 sudo 保留变量列表。脚本不使用 8010，仅停用冲突的发行版默认站点，遇到自定义冲突请换端口。站点文件含令牌，权限为 600，勿分享 `nginx -T` 输出。安全组只按需开放入口和受限 SSH，隧道端口仅监听回环。把 CVM 实际固定出口 IP 填入自建应用的可信 IP。

### 2. 配置本机与隧道

按 [服务环境变量示例](.env.example) 在仓库根目录私有 `.env` 填写以下值。尖括号表示占位符。

| 配置 | 用途 |
| --- | --- |
| `WECOM_ENABLED` | 默认 `false`。设置为 `true` 后启用回调与企微通知，独立于 `WECHAT_MODE` |
| `WECOM_CORP_ID`、`WECOM_AGENT_ID`、`WECOM_SECRET` | 企业 ID、应用数字 ID、自建应用 Secret |
| `WECOM_TOKEN`、`WECOM_ENCODING_AES_KEY` | 应用接收消息页设置的 Token 与 43 位 EncodingAESKey |
| `WECOM_API_BASE` | 直连默认 `https://qyapi.weixin.qq.com`。固定公网 IP 演示主路径设为 `http://<CVM_IP>/qyapi`（自动携带 `X-Proxy-Token`）；可选加固时改为 HTTPS 或本地 SSH 转发地址 `http://127.0.0.1:18080/qyapi` |
| `WECOM_PROXY_TOKEN` | 与 CVM 的 `PROXY_TOKEN` 一致，自动放入 `X-Proxy-Token`。直连企微时留空 |
| `WECOM_PUBLIC_URL` | 对手机可达的站点根地址，固定公网 IP 演示填 `http://<CVM_IP>`，配置域名证书后填 `https://<域名>`，留空不发免密/外链卡片 |
| `WECOM_CARD_MODE`、`WECOM_H5_BRIDGE_ENABLED` | `compatible`（默认双端兼容）或 `rich`（企微 App 模板卡片，失败降级 `textcard`）；是否签发 120 秒单次有效 H5 免密票据（默认 `true`） |
| `WECOM_PORTAL_API_TOKEN`、`WECOM_FLOW_KEYS` | 外部系统/Dify HTTP 节点凭 `X-Wecom-Portal-Token` 修改预设问题（留空关闭）；按 `flow_id -> Dify Key` 配置额外流程密钥（JSON 对象） |
| `WECOM_MAX_UPLOAD_MB` | 企微回调与 H5 `view=upload` 允许的单文件上限（默认 `10` MB，支持图片、语音、PDF、Office、TXT） |
| `CVM_SSH_TARGET` | `<用户>@<CVM_IP>` 或本机 SSH 配置中的主机别名，支持脚本参数 `-Target` 覆盖 |

按上方本地启动步骤运行服务和网关。远程对话沿用 `DIFY_BASE_URL`、`DIFY_API_KEY_JUNQIN`，已发布 Chatflow 的验签和执行节点需能回调网关。先核对 SSH 主机指纹并配置密钥登录，再在本目录另开 PowerShell。

```powershell
.\scripts\start_local_tunnel.ps1
```

隧道将 CVM 回环端口 18000 转到本机网关 8000，断线后每 5 秒重连，Ctrl+C 停止。自定义远端隧道端口时传 `-TunnelPort`。配置变更后重启业务服务。同步中性底部菜单（3 组 × 10 个 `click` 入口）可执行：

```powershell
.venv/Scripts/python.exe scripts/sync_wecom_menu.py --dry-run
.venv/Scripts/python.exe scripts/sync_wecom_menu.py
```

> **可选生产加固建议**：如需为出站 `/qyapi/` 额外加密，可在另一个终端运行 `ssh.exe -N -T -L 127.0.0.1:18080:127.0.0.1:80 <SSH目标>`，并将 `WECOM_API_BASE` 改为 `http://127.0.0.1:18080/qyapi`；如需面向公网正式访问，建议为 CVM 入口配置域名与 HTTPS（`WECOM_PUBLIC_URL=https://<域名>`）并按路径限制访问范围。

### 3. 验证回调与消息

1. 访问站点 `/api/junqin/wecom/mode`，检查 `data.enabled` 和 `data.configured` 均为真。此检查仅反映本地配置。管理后台接收消息 URL 填 `<WECOM_PUBLIC_URL>/api/junqin/wecom/callback`（如固定 IP 演示填 `http://<CVM_IP>/api/junqin/wecom/callback`），保存时 GET 验签并返回明文。POST 验签解密后先回空文本，支持文本、菜单点击/进入事件与图片/语音/文件。
2. 常规模式使用已绑定的 `sys_user.wecom_userid`，或在开启 `DEMO_ENABLED` 与 `SMS_TEST_CODE` 时发送「绑定 11位手机号」再发送「验证 6位码」自助绑定。在隔离演示模式可发送「切换 张明宇」「切换 林班主任」「切换 张经理」「切换 管理员」「切换 陈顾问」。切换会替换目标账号绑定、撤销涉及账号的 `wecom`/`wecom_h5` 登录并重置对话。不要在共用业务库试切身份。
3. 未绑定访客与各已绑定身份按权限分别展示底部菜单回应、`prospect`/各角色预设问题（回复数字即触发）与队友模块占位；点 H5 卡片自动带 120 秒单次票据进移动工作台或 `?view=upload` 材料上传页（学生上传后可直接「用于请假 / 用于投诉」一次预填附件）。张明宇发送「我的请假和成绩」再回复「继续」，通知在事务提交后优先经企微发送，远端通知中心保留站内通知，无绑定时沿用原微信通道。
4. `MsgId` 与菜单事件在单进程内去重 5 分钟，最多 4096 条。后台任务、H5 票据和登录令牌缓存在进程内，重启会丢失在途任务与未兑换票据并按需重签；预设覆盖写入 `tmp/wecom_portal_overrides.json`，可通过 `/api/junqin/wecom/presets*` 由管理员/经理或凭 `X-Wecom-Portal-Token` 修改并热生效。Dify 会话 ID 按企微成员和本地用户持久化到 `integration_sync_log` 入站回执，复用现有表，无需迁移。验证命令为 `.venv/Scripts/python.exe -m pytest -q tests/test_wecom.py tests/test_wecom_events.py tests/test_wecom_media.py tests/test_wecom_portal.py`。
