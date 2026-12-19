# lvqing_service（教育机构 AI 客服服务）

对应任务卡：M0-06 模型接入、M0-10 监控告警、M2-01/03/04/05/06/09/10/11/13/14。
负责人：lvqing；端口：`8003`；所有接口统一返回 `{"code":0,"message":"ok","data":...}`。

## M0-06 共享模型调用接口

`POST /api/lvqing/llm/invoke` 会调用吕庆的 Dify Chatflow。主模型、备用模型和固定失败提示由 Dify 工作流处理；该接口不会在 Python 中切换模型。Dify Key 从本地 `.env` 读取，示例见 `.env.example`。

请求示例：

```json
{"scene":"team_check","prompt":"Reply OK only.","messages":[],"allow_fallback":true}
```

成功响应的 `data` 包含 `reply`、`model_used`、`is_fallback` 和 `conversation_id`。Dify 不返回所用模型的降级状态时，`is_fallback` 为 `null`。

## M2-04 Dify 客服 Agent

客服 Chatflow `M2-客服Agent-意图识别与知识问答` 在 Dify 内完成意图分类、公开知识库检索和回答。主分类模型为 `DeepSeek-V4.1-Flash`，备用分类模型为 `deepseek-v4-flash`；Python 不负责在这些模型之间切换。用户重新发布后，本地 API 复测中问候和感谢通过，天气闲聊、连续对话及新加坡准备问题仍未达到预期。最新本地 DSL 已调整分类温度和类别边界；需重新导入、Preview 验收并发布。模型真实故障分支仍未做故障注入验证。

此前已发布版本的 Dify“引用和归属”已开启；本地临时 SQLite 联调确认 `/api/lvqing/chat/message` 返回 `code=0`，`citations` 包含知识来源。旧版导出曾完成 11 次 Preview 检查，但不包含本轮分类修正。当前最新版导出位于 `dify/lvqing/M2-04_customer_service_intent_knowledge.yml`，需要重新导入现有应用、Preview 检查并发布。分类及回答模型的真实故障分支都未做故障注入验证。详细操作与限制见 [M2-04 使用说明](../../docs/模块功能使用说明/M2-04_客服意图识别与多意图处理_使用说明.md)。

## 目录结构

```
backend/lvqing_service/
├── main.py              # FastAPI 入口，lifespan 自动建表 + 种子配置 + 知识库入库
├── config.py            # 环境变量配置（不硬编码密钥）
├── db.py                # MySQL 连接；连不上时按 LVQING_DB_FALLBACK 降级 SQLite
├── models.py            # SQLAlchemy 模型（知识库、会话、项目、活动、工单等）
├── errors.py / utils.py # 统一错误与脱敏/时间工具
├── deps.py              # DB 依赖与响应封装
├── schemas/             # Pydantic 请求模型
├── routers/             # chat / llm / knowledge / projects / events / intents / handoff / monitor
├── services/
│   ├── chat_service.py      # 多轮对话编排（意图、槽位、RAG、推荐、报名、转人工）
│   ├── llm_service.py       # 内部客服流程使用的模型配置与监控
│   ├── dify_service.py      # M0-06 共享接口的 Dify Chatflow 调用
│   ├── customer_service_dify.py # M2 客服意图与知识问答 Dify Chatflow 调用
│   ├── knowledge_service.py # 文档切片入库、检索、问答
│   ├── embedding.py         # 本地哈希向量 / 可选 BGE-small-zh-v1.5 语义向量
│   ├── recommend_service.py # 项目推荐打分
│   ├── event_service.py     # 活动列表、报名、取消、候补
│   ├── handoff_service.py   # 转人工工单与线索沉淀
│   ├── intent_service.py    # 7 大意图 + 特殊意图 + 多意图/指代消解
│   ├── slot_service.py      # 学历/国家/联系方式等槽位抽取
│   ├── external.py          # zenan 线索 / wenhao 通知调用（可 Mock）
│   └── monitor_service.py   # 请求指标与告警
├── scripts/
│   ├── ingest_knowledge.py  # 手工入库知识库
│   └── seed_demo.py         # SQLite 演示数据（项目/活动）
└── tests/                   # pytest，SQLite 隔离
```

## 启动

```bash
# 方式一（与团队文档一致）：进入服务目录
cd backend/lvqing_service
pip install -r requirements.txt
uvicorn main:app --reload --port 8003

# 方式二（在仓库根目录执行）
pip install -r backend/lvqing_service/requirements.txt
python -m uvicorn backend.lvqing_service.main:app --host 127.0.0.1 --port 8003 --reload
```

启动后访问：

- Swagger：`http://127.0.0.1:8003/docs`
- 健康检查：`http://127.0.0.1:8003/health`、`http://127.0.0.1:8003/api/lvqing/health`

默认会自动建表、写入默认模型/意图配置，并在知识库为空时入库 `docs/` 下 6 个面向客户的文档
（企业信息、问答对文本版、新加坡/德国项目文档、新加坡/德国留学政策指南）。公司新人指南属于员工内部资料，不进入客服检索。

## 常用环境变量（根目录 `.env` 可放，代码不硬编码密钥）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DB_DSN` | 由 MYSQL_* 拼装 | 完整数据库 DSN；不填则使用 `mysql+pymysql://root:@127.0.0.1:3306/education_service` |
| `LVQING_DB_FALLBACK` | `1` | MySQL 连接失败时是否降级 `data/lvqing_dev.db`（SQLite） |
| `MOCK_BASE_SERVICES` | `1` | zenan 线索 / wenhao 通知 / junjie 审计走 Mock |
| `MOCK_LLM` | `0` | 强制 LLM 走本地 Mock（离线演示/测试） |
| `LVQING_PORT` | `8003` | 服务端口（仅用于启动脚本参考） |
| `LVQING_DATA_DIR` | `backend/lvqing_service/data` | 工单、清单、向量、降级 SQLite 的存放目录 |
| `LVQING_AUTO_INGEST` | `1` | 启动时知识库为空则自动入库 |
| `LVQING_AUTO_SEED` | `1` | 启动时写入默认模型/意图配置 |
| `HUMAN_ONLINE_HOURS` | `工作日 9:00-18:00` | 人工在线时段 |
| `KNOWLEDGE_EFFECTIVE_DATE` | `未核验` | 未单独核实来源时使用；不得把导入日期当作内容生效日期 |
| `EMBEDDING_PROVIDER` | `hash` | 离线默认；安装可选依赖后设为 `bge_small_zh` |
| `EMBEDDING_MODEL_NAME` | `BAAI/bge-small-zh-v1.5` | 中文本地向量模型名称 |
| `EMBEDDING_CACHE_DIR` | `LVQING_DATA_DIR/models` | 模型缓存目录；不提交模型文件 |
| `ZENAN_BASE_URL` / `WENHAO_BASE_URL` / `JUNJIE_BASE_URL` | `http://127.0.0.1:8002` / `8004` / `8005` | 跨组服务地址 |
| `DIFY_API_BASE_URL` | `http://192.168.2.137/v1` | M0-06 Dify API 地址 |
| `DIFY_APP_API_KEY` | 空 | M0-06 Dify 应用密钥，仅放在本地 `.env` |
| `DIFY_M2_CHATFLOW_API_KEY` | 空 | M2 客服意图与知识问答 Chatflow 密钥，仅放在本地 `.env` |
| `DIFY_API_TIMEOUT_SECONDS` | `60` | 两个 Dify 应用调用超时秒数 |
| `LLM_TIMEOUT_SECONDS` / `LLM_RATE_LIMIT_PER_MINUTE` | `15` / `60` | LLM 超时与限流 |

内部客服流程使用的模型 API Key 通过 `llm_model_config.api_key_env` 指向的环境变量读取；模型管理接口不会返回明文 Key。

本地语义向量试点：在 (s_py311) 环境安装 `backend/lvqing_service/requirements-embedding.txt`，在本地 service `.env` 中设置 `EMBEDDING_PROVIDER=bge_small_zh`，重启服务后首次运行会下载/加载模型。随后调用 `POST /api/lvqing/knowledge/reindex` 为有效知识切片重建向量；返回值中的 `embedding_model` 应为 `sentence-transformers:BAAI/bge-small-zh-v1.5`。没有成功重建前，旧向量不会被误用，但未建索引的有效行会在搜索时临时用当前模型计算。`reindex` 只处理已有行，不负责导入文档。

## 主要接口（前缀 `/api/lvqing`）

| 模块 | 方法 | 路径 | 任务卡 |
| --- | --- | --- | --- |
| 模型接入 | POST | `/llm/invoke` | M0-06 |
| 模型接入 | GET | `/llm/models`、`/llm/models/health` | M0-06 |
| 模型接入 | PUT/POST | `/llm/models/{code}`、`/llm/models/{code}/reset` | M0-06 |
| 模型接入 | GET/PUT | `/llm/scenes`、`/llm/scenes/{scene}` | M0-06 |
| 监控 | GET | `/monitor/metrics`、`/monitor/alerts` | M0-10 |
| 监控 | POST | `/monitor/alerts/{id}/ack` | M0-10 |
| 知识库 | POST | `/knowledge/ingest`、`/knowledge/reindex`、`/knowledge/answer` | M2-01/05 |
| 知识库 | GET | `/knowledge/stats`、`/knowledge/manifest`、`/knowledge/search` | M2-01/05 |
| 意图 | POST | `/intent/classify` | M2-04 |
| 意图 | GET | `/intents` | M2-04 |
| 对话 | POST | `/chat/message` | M2-04/05/06/09/10/11/13/14 |
| 对话 | GET/DELETE | `/chat/history/{session_id}`、`/chat/session/{session_id}` | M2-05 |
| 项目 | GET | `/projects`、`/projects/{id}` | M2-03 |
| 推荐 | POST | `/recommend` | M2-06 |
| 活动 | GET/POST | `/events`、`/events/{id}`、`/events/{id}/register` | M2-09 |
| 活动 | POST/GET | `/events/registrations/{id}/cancel`、`/registrations` | M2-09 |
| 转人工 | GET/POST | `/handoff/status`、`/handoff/tickets`、`/handoff/tickets/{id}/ack`、`/handoff/tickets/{id}/contact` | M2-11 |

说明：
- `/chat/message` 请求体：`{"message":"...","session_id":"可选","user_id":可选,"channel":"web"}`。`channel` 支持 `web`、`h5`、`wechat_official_account`、`wecom`、`mini_program`；跨渠道续聊需复用同一 `session_id`。
- 对话输出包含 `reply/intents/intent_codes/recommendations/citations/handoff/slots/clarify` 等。
- 客服常见问题与公司/业务/政策知识问题经 M2 Dify Chatflow 分类并检索对应公开知识库。报名、投诉、危机和转人工等特殊业务仍由 Python 客服流程按既有规则处理。Chatflow 故障时使用本地客服 RAG 兜底；Python 不负责在 Dify 模型间切换。
- M2 客服 Chatflow 的工作流导出见 `dify/lvqing/M2-04_customer_service_intent_knowledge.yml`；使用单独的 `DIFY_M2_CHATFLOW_API_KEY`，与 M0-06 的 `DIFY_APP_API_KEY` 分开。
- 联系方式（手机号、邮箱）在回复、历史记录、报名信息、工单中都做脱敏（如 `138****5678`）。
- 活动报名重复 -> HTTP 409；活动不存在 -> HTTP 404；参数错误 -> HTTP 400，`code=4001`。
- 知识库切片和向量存 `knowledge_base` 表；文档清单写入 `data_dir/knowledge_manifest.json`。`/knowledge/stats` 的 `total_chunks` 包含旧测试行，`usable_chunks` 是有标题和正文的有效行数，`ignored_empty_chunks` 是跳过的空行数。
- Windows PowerShell 5.1 发送带中文路径的 JSON 时，先用 `[System.Text.Encoding]::UTF8.GetBytes($body)` 转成 UTF-8 字节，再传给 `Invoke-RestMethod -Body`；否则接口可能收不到正确的 `keys`。指定 `keys` 但没有匹配文档时返回 HTTP 400、`code=4001`。

## 手工操作

```bash
# 重新 / 指定入库（仓库根目录执行）
python backend/lvqing_service/scripts/ingest_knowledge.py
python backend/lvqing_service/scripts/ingest_knowledge.py --keys "docs/公司信息/企业信息.docx" --version v2

# SQLite 演示数据（表为空时才写）
python backend/lvqing_service/scripts/seed_demo.py
```

## 测试

```bash
# 仓库根目录
python -m pytest backend/lvqing_service/tests -q
```

本轮在 Python 3.11 `(s_py311)` 环境完整回归：41 个用例通过。
覆盖：健康检查/OpenAPI、模型列表与调用、场景配置、监控告警、意图识别（含指代/多意图）、
知识库入库/检索/问答/重建索引、多轮对话（推荐/报名/脱敏/转人工/危机）、项目查询推荐、
活动报名取消与校验、工单与线索（含脱敏）。

## 与前端/其他组对接约定

- 统一响应：`{"code":0,"message":"ok","data":...}`；业务错误 `code != 0` 且带 HTTP 状态码。
- 跨组调用（Mock 可关）：
  - `POST /api/wenhao/notify/send`：活动报名成功通知。
  - `POST /api/zenan/leads`：转人工/留资沉淀线索。
  - `POST /api/junjie/audit/check`：AI 对话触发报名/取消前的审计校验（未参与联调时 Mock 返回 approved）。
- 数据脱敏：联系方式全链路脱敏；LLM Key 永不明文返回。
- 演示/离线：内部客服流程可通过 `MOCK_LLM=1` 使用本地模板；M0-06 的 `/llm/invoke` 始终调用 Dify，由 Dify 工作流处理模型降级。

## 已知边界

- 向量检索使用 512 维哈希向量 + 词面重合分，未接入真实 embedding；后续可替换 `embedding.py`。
- 工单与向量以 `data_dir` 下 JSON/JSONL 持久化，便于联调；与主库表 `ai_audit_log` 等后续可迁移。
- 内部客服流程真实调用需要配置模型 Key 与 endpoint；M0-06 共享接口需要配置 Dify App Key。
