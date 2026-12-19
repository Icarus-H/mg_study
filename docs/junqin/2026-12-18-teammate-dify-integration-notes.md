# 2026-12-18 跨组 Dify 与企微本地试联调探索记录

> **用途**：记录在「明日正式全队合流」前，基于本地同步的全员分支（不合并）与团队共享 Dify 实例（`http://192.168.2.137`）对各队友 Dify / API 接口做的只读探查、兼容性判断与本地企微试接入状态。  
> **安全边界**：本记录不包含任何真实 API Key、数据库密码或云服务器公网 IP；本地试接入的额外流程密钥与开关仅保存在被 `.gitignore` 忽略的根 `.env`（`WECOM_FLOW_KEYS`）及 `backend/junqin_service/tmp/wecom_portal_overrides.json` 中，不影响受追踪代码与默认 `enabled: false` 基线。

---

## 一、Git 分支与本地文档基线（2026-12-18 22:55）

| 分支 | 最新提交 | 是否合并到 `feat/junqin` | 仓内 Dify DSL / 使用说明现状 |
| :--- | :--- | :--- | :--- |
| `dev` (`origin/dev`) | `e72036b` | 基线（含俊钦底座 + 文浩合入） | 含 `junqin` 底座、`wenhao` 4 份 Dify、各组 `M0-08`/`M1`/`M2` 使用说明 |
| `feat/junqin` | 当前开发分支 | 当前工作分支 | 5 份 `dify/junqin/*.yml`、企微 Bot 2.0、5 份使用说明、`sql/junqin_*.sql` |
| `feat/lvqing` | `e1b9eae` | **未合并**（仅拉取参考） | `dify/lvqing/M0-06_model_fallback.yml`、6 份 `M0-06/M0-10/M2-*` 使用说明 |
| `feat/zenan` | `7f9acbb` | **未合并**（仅拉取参考） | `dify/zenan/{EX-01,EX-02,EX-04,EX-05}_*.yml`、7 份 `M1-*/M3-12/EX-01` 使用说明 |
| `feat/wenhao` | `e72036b` | 已合入 `origin/dev`（未合入 `feat/junqin`） | `dify/wenhao/{M0-08,M2-13,M3-10,M2-12}`、5 份使用说明 |
| `feat/junjie` | `db14e44` | **未合并**（仅拉取参考） | 含 `backend/junjie_service/`（M3-06/M5）；`dify/junjie/` 仅 `.gitkeep`、暂无使用说明 |
| `feat/qimei` | `e795a42` | **未合并**（仅拉取参考） | `dify/qimei/qimei_assistant.yml`、3 份 `M4-*` 使用说明 |

> 注：本机 `http://127.0.0.1:80` 当前为 `0` 个应用且未配大模型，因此本地企微联调统一连接团队共享 Dify 实例 `http://192.168.2.137`（共 39 个应用，包含俊钦 5 个已发布应用及各队友已导入应用）。

---

## 二、队友 Dify 流程试调结果与兼容分类

| 成员 / 流程 | 共享 Dify 应用状态 | 试调结果 | 分类判定与企微接入决策 |
| :--- | :--- | :--- | :--- |
| **俊钦 (`M0-05` / `M4-01` / `M3-08` / `M4-03`)** | 5 应用已发布、均有 Key | `junqin_main` `status=200`；`M4-03` 摘要 `succeeded`（`summary`/`category`） | **✅ 正常在线**，作为 `junqin_main` 主线 |
| **吕庆 `M2-客服Agent-意图识别与知识问答`** (`5d4df56b`) | `advanced-chat` 已发布、有 Key、`inputs=[]`、`http=[]` | **实测通过**：提问「有哪些留学课程可以选择？」返回 `HTTP 200`，`answer` 长度 889 字 | **✅ 本机已试接入企微 `m2_customer_service`**（未绑定访客、管理员可测）。<br>**兼容提示**：模型回复带原始 `<think>...</think>` 思考过程文本，正式合并时建议在 Dify 节点或出站清洗过滤 `<think>` 标签 |
| **泽楠 `EX-02_数据抽取`** (`fb3af872`) | `workflow` 已发布、有 Key、必填 `text`、`http=[]` | **实测通过**：传入文本样本返回 `wf_status=succeeded`，输出 `extraction_result` & `extraction_model` | **✅ 本机已试接入企微 `m1_customer_eval`**（需后端支持 `dify_workflow`，经理/管理员可测）。<br>**待对齐**：完整 `M1` 研判还需调用 `zenan_service:8002` 规则引擎与画像接口，当前仅接通 Dify 信息抽取节点 |
| **吕庆 `M0-06 模型降级基类`** (`97dd7bc0`) | `advanced-chat` 已发布、有 Key | **实测报错**：`HTTP 400 · Model deepseek-flash not exist.` | **⚠️ 环境/模型配置兼容问题**：工作区中模型命名为 `deepseek-v4-flash`，`deepseek-flash` 未配置导致主节点失败（需吕庆在 Dify 检查模型名或异常处理分支） |
| **齐镁 `学生智能助手`** (`489b74fd`) | `advanced-chat` 已发布、有 Key、必填 `binding_code`、回调 `{{#env.QIMEI_API_BASE#}}/api/qimei/chat/dify/messages` | 传 `binding_code=STU001` 返回 `HTTP 200`（内容：「本轮未取得有效回复，请检查绑定是否有效。」） | **⏸ 留逻辑占位 (`m4_student_care`)**：① 鉴权机制走 `qimei` 独立 `binding_code` 而非 `verify-context`/`session_token`；② 需启动 `qimei_service:8006` 且内网/公网环境变量 `QIMEI_API_BASE` 可达 Dify |
| **文浩 `M2-13` / `M3-10` / `M0-08`** | 3 应用已发布但 **`keys=0`**，回调硬编码 `http://host.docker.internal:8000/api/wenhao/...` | 缺少 API Key，无法直接调用 | **⏸ 留逻辑占位 (`m3_todo_center`)**：① 需生成各应用 API Key；② 共享 Dify 在局域网独立主机运行，回调 `host.docker.internal:8000` 会指向 Dify 宿主机自身而非业务网关机器，合并联调需改为网关局域网 IP + 启动 `wenhao_service:8004` |
| **俊杰 `M3-04` / `M3-07` / `M5-01` / `M5-03`** | `M3-04`/`M3-07` 无 API Key；`M5-01`/`M5-03` 有 Key 但必填 `date_range` + `sql_stats` + `customers_json`/`reports_json` | `M5-01` 传空 JSON 仅返回「sql_stats 未提供任何统计指标」提示；仓内缺 `dify/junjie/*.yml` 与使用说明 | **⏸ 留逻辑占位 (`m3_daily_report` / `m5_smart_report`)**：① 内部流程强耦合 `junjie_service:8005` 的 SQL 聚合输入，无法从企微自然语言直接调通；② 缺 Dify 接口使用说明与口述日报 API Key |

---

## 三、本轮新增本地支持能力（支持 Workflow 热接入）

为兼容泽楠 `EX-02` 等 **Dify Workflow（非 Chatflow）** 应用并保持仓内配置纯净：
1. [wecom_portal.py](file:///c:/Users/Windows/Desktop/课程/Projects/EducationServiceSystem/backend/junqin_service/app/services/wecom_portal.py) 允许运行期覆盖文件 `tmp/wecom_portal_overrides.json` 中携带 `"flows"` 对已定义槽位做白名单浅合并（`enabled`、`kind`、`input_field`、`placeholder_reply`），**严禁覆盖 `allowed_roles`**，且修改预设问题时保留原有 `flows` 覆盖。
2. [wecom.py](file:///c:/Users/Windows/Desktop/课程/Projects/EducationServiceSystem/backend/junqin_service/app/services/wecom.py) 的 `_extra_chat` 新增 `kind == "dify_workflow"` 分支：调用 `dify.workflow(..., {input_field: clean(query)})`，自动提取结果摘要或紧凑 JSON 并经 `clean()` 脱敏、限长 1200 字回发，失败时友好降级。
3. 企微模块自测（`tests/test_wecom*.py`）全部 **49 passed**，Ruff 检查/格式校验全部通过（56 文件）。

---

## 四、明日正式合并前对齐清单（供全队核对）

1. **统一鉴权对接**：建议齐镁、俊杰与文浩在正式联调前核对 [verify-context / auth_client.py](../TEAM_DEV_GUIDE.md) 契约，避免再各自维护独立 `binding_code` 或匿名回调。
2. **Dify 回调地址环境化**：共享 Dify 实例回调 `http://host.docker.internal:8000` 仅对同机 Docker 有效；明日全队各自服务接同一 Dify 时须统一指向启动网关的内网地址，并在 Dify 放行目标网段 SSRF。
3. **补充应用 API Key 与文档**：俊杰 `M3-04` / `M3-07` 与文浩 `M2-13` / `M3-10` / `M0-08` 须补充 API Key 并对齐入参说明；吕庆 `M0-06` 需修正不存在的 `deepseek-flash` 模型引用，`M2` 客服建议处理 `<think>` 输出。
4. **本地隔离开关**：当前本机 `.env` 中的 `WECOM_FLOW_KEYS` 与 `tmp/wecom_portal_overrides.json` 已开启 `m2_customer_service`（吕庆）和 `m1_customer_eval`（泽楠），不影响仓库默认 `enabled: false` 与明日平滑切换。
