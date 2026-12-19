# 俊钦 Dify 接入

五份应用使用 DSL 0.7.0。先启动俊钦服务（8001）和网关（8000），在[工作台](http://localhost:8000/junqin_web/)确认测试账号能登录。Dify 容器须能访问网关回调地址：同机 Docker 默认用 `http://host.docker.internal:8000/api/junqin/`；若接入局域网远程 Dify 服务器（如团队共享实例），须在仓库根目录 `.env` 设置 `GATEWAY_HOST=0.0.0.0` 并重启网关，将 4 个 HTTP 回调节点（`5003`/`1003`/`2004`/`3004`）中的 `host.docker.internal:8000` 替换为本机局域网网关地址（`http://<本机局域网IP>:8000`），同时确保 Dify 服务端 SSRF 策略与本机防火墙放行对应网段与 `8000` 端口。工作台和 H5 链接应指向用户浏览器可达的网关地址。

## 导入顺序

在 Dify 工作室（本机 Docker 为 [http://localhost:80/apps](http://localhost:80/apps)，局域网共享实例用实际服务器地址）逐个导入。模型、工作流工具由工作区授权，导入文件不含密钥。

| 文件 | 发布前操作 |
| --- | --- |
| `M0-05_auth_verify_tool.yml` | 测试有效和失效会话，发布为工作流工具 `junqin_auth_verify`，可与 M4-03 同时导入。 |
| `M4-03_complaint_summary_workflow.yml` | 选择支持 JSON 输出的模型，测试 `content`，核对输出 `summary` 和 `category`，发布为 Workflow。 |
| `M4-01_student_workflow.yml` | 选择模型，发布为工作流，再发布为工具 `junqin_student`。 |
| `M3-08_enterprise_workflow.yml` | 选择模型，发布为工作流，再发布为工具 `junqin_enterprise`。 |
| `M0-05_pre_auth_router.yml` | 重新绑定上面两个工具，检查变量映射后发布 Chatflow。 |

## 各组接入鉴权

泽楠、吕庆、文浩、俊杰、齐镁可单独挂载 `junqin_auth_verify`。将后端传入的 `session_token` 直接绑定到工具，禁止填入模型提示词。按需设置 `required_permission`（如 `leave.approve`，留空仅校验登录）和 `include_profile`（默认 `true`，无需摘要时选 `false`）。工具请求 `POST /api/junqin/auth/verify-context`。

仅当字符串 `authorized` 等于 `"true"` 才继续。成功时读取 `user_id`、`student_id`、`role_code`、`real_name`、`permissions_json`（动作码数组）、`basic_profile_json`、`profile_summary_json`。失败时仅展示 `fallback_message`，不向模型传递档案。业务服务仍须重新校验权限与数据归属。

## 主流程与子工具映射

主流程中 `provider_id` 尾号为 `0002`、`0003` 的工具为占位值，分别对应学生和企业工作流。导入后重新选择本工作区同名工具。若需要重建工具节点，保留原分支，将下游解析节点的 `raw` 绑定到新工具的 `text` 输出。两个工具均返回 `answer`、`intent_queue`、`active_slot`、`preview_action`，输入映射相同。

| 参数 | 来源 | 用途 |
| --- | --- | --- |
| `query` | `sys.query` | 当轮原文 |
| `session_token` | `conversation.session_token` | 回调时作为 `X-Session-Token`，勿传入模型提示 |
| `role_code` | `conversation.role_code` | 限定可选动作 |
| `permissions_json` | `conversation.permissions_json` | 每轮按最新动作码裁剪提示词和待办 |
| `intent_queue` | `conversation.intent_queue` | 副意图 JSON 数组，回复「继续」按序处理 |
| `active_slot` | `conversation.active_slot` | 当前动作、已填字段、缺项与轮次 |
| `preview_action` | `conversation.preview_action` | 成功预览后仅下一轮可单独确认 |

主流程每轮调用 `POST /api/junqin/internal/dify/verify-session`，校验身份与对话权限，刷新 `basic_profile_json` 与 `permissions_json`。会话或角色变化后清空队列、槽位和待确认动作。明确查询及「确认」「取消」「继续」跳过模型。写操作置信度低于 0.75 时先澄清，连续三轮缺项时转到 H5 表单。取消或切换话题会清空槽位。

子工作流将 `action`、`params` 和原文 `query` 交给 `POST /api/junqin/internal/dify/execute` 复核。成功读取 `data.answer`，业务错误显示 `message`，无有效回执时提示核对工作台。投诉摘要由后端直接调用 M4-03，使用 Dify 的 `data.outputs`，该流程无需回调网关。

## 连接后端

从 M0-05 和 M4-03 各自的「访问 API」页面获取应用级密钥。在仓库根目录的本机 `.env` 配置后重启俊钦服务。根目录配置优先，兼容 `backend/junqin_service/.env`。

```dotenv
DIFY_BASE_URL=http://localhost:80
DIFY_API_KEY_JUNQIN=
DIFY_SUMMARY_API_KEY=
DIFY_TIMEOUT=20
```

`DIFY_API_KEY_JUNQIN` 对应主流程的 `/v1/chat-messages`（兼容旧变量 `DIFY_CHAT_API_KEY`），`DIFY_SUMMARY_API_KEY` 对应摘要的 `/v1/workflows/run`；接入真实远程大模型时建议将 `DIFY_TIMEOUT` 设为 `20`（`.env.example` 缺省 `4` 秒用于本地未配模型时快速降级）。仅允许可信人员查看运行日志和短期登录令牌。勿在网页、DSL 或提交中保存凭据。

## 联调验收

- 未登录时应引导登录。登录后通过后端代理传入 `inputs.session_token` 与 `query`。连续对话沿用同一 `conversation_id`，切换身份后开启新对话。
- 张明宇输入「我的请假进度和成绩」，确认先返回请假记录，再回复「继续」查询成绩。输入「我要请事假」，确认提示补充起止时间与事由。连续三轮缺项后检查 H5 请假链接。
- 林班主任输入「同意编号为 N 的请假」，将 N 替换为本班待审批单号。核对预览后单独回复「确认」，改分同样需要二次确认。回执缺失时先核对工作台，避免重复写入。
- 用「签证预约已改期，仍未收到新的预约单」测试 M4-03。摘要最多 120 字，分类限签证办理、院校申请、生活服务、其他。模型缺失或超时时由后端切换到本地规则摘要。
