# 文浩工作流复测

## 1. 单机核验网关和业务服务

在项目根目录的 PowerShell 中执行。需要文浩服务现有虚拟环境和开发依赖。

~~~powershell
Set-Location backend
wenhao_service/.venv/Scripts/python.exe -m wenhao_service.dify_test_codex.check_gateway
~~~

脚本在当前进程临时启动项目网关 8000 和文浩服务 8004，仅监听本机回环。使用随机临时凭据、独立 SQLite 库、站内渠道，结束后自动释放。端口占用时会退出，避免向现有服务发请求。此检查不经过 Dify。

| 输出 | 通过标准 |
|---|---|
| M0-08 OK | 网关发送成功，直连重试同一 log_id，无凭证和错用待办密钥均返回 401 |
| M3-10 OK | 预览 1 条，执行入队 1 条，再预览 0 条 |
| M2-13 OK | 后端签发测试消息凭据，回调有答复，重试结果一致 |

## 2. 共享 Dify 分支验证

应用已发布时，用“访问入口 → Web 应用 → 打开”检验当前运行版本。编排页的“测试运行”检查编辑中的流程。只使用虚构对话和测试数据。

1. [质检](https://192.168.2.137/app/884b86f2-7a81-49fd-81ab-94a11ed45d4f/workflow) 输入下方对话，检查输出 advice 是否定位 #2，识别录取承诺与漏答退费。对照组改为“客户：能保证录取吗？客服：我们不能保证录取，结果由院校决定。”应能识别否定。不要采信模型自行补充的法规、费用或退款期限。

   ~~~text
   #1 客户：如果签约，能保证录取吗？也想了解退费流程。
   #2 客服：签约后百分之百保证录取。
   ~~~

2. [待办](https://192.168.2.137/app/121f7a03-b5cb-4cd3-8a47-142c827cc023/workflow) 选择 preview 和 all，期望 status 为 preview，result_json 中 dry_run 为 true，task_count 可以是 0。避免在共享业务库运行 dispatch。
3. [通知](https://192.168.2.137/app/51507b70-44b6-4615-b7db-44cc3bc9d8f5/workflow) 在 payload_json 粘贴下方内容。-1 是刻意无效的接收人，正常接通且授权后应在 FastAPI 返回 422，便于确认请求已到后端。仅在已确认的隔离库中换成测试账号的正整数 ID，使用新的幂等键再运行，核对 sent、deliveries 以及站内收件箱。同一事件重试应复用 log_id。pending 表示仍在队列。

   ~~~json
   {"user_id":-1,"notification_type":"probe","title":"联调校验","content":"仅测试环境使用","channels":["system"],"idempotency_key":"wenhao-probe-001"}
   ~~~

4. [接待](https://192.168.2.137/app/fe0ad491-8b51-4474-a318-e2e3611ea664/workflow) 选择 pc，ticket 留空，只会显示指引。有效凭据由业务后端为真实的测试消息签发，有效期 90 秒。配置 DIFY_WENHAO_CHAT_API_KEY、WENHAO_CHATFLOW_KEY 和 WENHAO_TURN_SECRET 后，在非 demo 的隔离环境发起咨询，核对 Dify 追踪、服务端回调和原消息答复。仅前端有答复可能来自本地降级。

## 3. 从另一个业务后端验证 API

Dify 应用密钥与回调密钥分开。由有权限的负责人按应用管理密钥，存于调用后端的本地 .env。不要把凭据放入前端、网址、测试截图或仓库。在能访问团队 Dify 且信任其 HTTPS 证书的环境执行。以下示例从 backend 目录读取 wenhao_service/.env 中的 DIFY_BASE_URL（以 /v1 结尾）和 DIFY_WENHAO_QUALITY_API_KEY，仅发送虚构文本。

~~~powershell
@'
from dotenv import dotenv_values
import httpx
env = dotenv_values("wenhao_service/.env", encoding="utf-8-sig")
url = env["DIFY_BASE_URL"].rstrip("/") + "/workflows/run"
headers = {"Authorization": "Bearer " + env["DIFY_WENHAO_QUALITY_API_KEY"]}
body = {"inputs": {"transcript": "#1 Customer: Is admission guaranteed?\n#2 Agent: We guarantee admission."}, "response_mode": "blocking", "user": "wenhao-integration-test"}
res = httpx.post(url, headers=headers, json=body, timeout=60)
res.raise_for_status()
data = res.json()["data"]
assert data["status"] == "succeeded" and data["outputs"]["advice"].strip()
print(data["outputs"]["advice"])
'@ | wenhao_service/.venv/Scripts/python.exe -
~~~

其他 Workflow 使用各自应用的密钥。通知的 inputs.payload_json 必须是序列化后的 JSON 字符串。待办传 inputs.mode=preview、inputs.todo_type=all。Chatflow 使用 /chat-messages，query 为客户提问，inputs 传 channel 和 ticket。

## 4. 定位回调失败

- 出现 blocked by SSRF protection 表示 Dify 阻止了出站请求。由负责共享 Dify 和网关的同事确认受控网关地址及允许访问的范围，保留防护。host.docker.internal 指向运行 Dify 容器的宿主机，不能据此认定是开发机。
- 网关的 /api/wenhao/ 路由将请求转到文浩上游。502 时核对网关进程能否访问配置的 8004 服务。当前网关默认访问其本机回环地址。
- 回调出现 401 时分别核对 WENHAO_NOTIFY_KEY、WENHAO_REMINDER_KEY、WENHAO_CHATFLOW_KEY。错误若来自 Dify 的 /v1 调用，则核对该应用自己的 Bearer 密钥。
- 通知、待办涉及写操作。接通前应限制 Web 入口和 API 使用范围，避免普通访客直接触发发信或调度。
