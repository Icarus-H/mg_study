# M4 AI 留学管家设计方案与接口对齐说明

> 2026-12-20 · 学生门户 · 俊钦  
> 登录后留在官网。正式学生点击「进入正式学生中心」先看总览，再从导航或「开始对话 →」卡片进入 AI 留学管家。请假、反馈可在对话中核对并确认，原有表单仍可使用。

## 1. 谁在什么情况下使用

学生可能在手机上赶着查考试日期，也可能在电脑上慢慢核对几所院校的申请材料。两种情况下都先给出能读懂的答复，再提供与问题相关的下一步。学生无需记住负责团队、系统名称或菜单位置。

| 场景 | 学生可能问 | 首屏答复和下一步 |
| --- | --- | --- |
| 留学申请 | 我的申请到哪一步了？ | 按学校和专业列出当前阶段、材料状态及截止日期，可打开申请进度。没有数据时请学生向顾问核对。 |
| 学业管理 | 下周有哪些考试？ | 列出已知日期和待办。国家或考试名称不清时在当前会话追问，可查看学业截止日或个人成绩。 |
| 海外生活 | 到校后怎么找住宿、认识同学？ | 给出生活建议，有社区推荐时展示公开帖子摘要。继续在本轮讨论，避免跳到未接入的页面。 |
| 心理陪伴 | 最近压力很大，可以聊聊吗？ | 先回应感受，再提供可选择的建议、求助资源及温和追问。学生决定是否继续，界面不作诊断。 |
| 个人事务 | 我要请假。 | 逐项询问类型、起止时间和事由。核对预览后可确认提交或取消。提交后等待老师审批。 |

设计原则以可观察的行为验收。**极简、沉浸**意味着默认收起导航，保留单列阅读和持续可见的输入区。**专业、可信赖**意味着日期、金额、办理进度以服务回执为准，缺字段时不猜测，出错时给出重试路径。**温暖**体现在衬线欢迎语和允许学生自行决定下一步。**轻量化**采用浏览器原生模块、DOM、CSS 和线性 SVG，无需安装聊天框架或构建前端。

## 2. 本次 `/grill-me` 已确认的四项裁决

| 冲突点 | 采用的方案 | 实施边界 |
| --- | --- | --- |
| 目录与入口归属 | `student.js` 将 `#student` 归到 `#student/overview`。有 M4 时「总览」右侧紧邻「AI 留学管家」，总览另有醒目的入口卡片。 | 两处均打开 `#student/butler` 白色沉浸对话页。主动进入学生中心时复核学籍。管家顶栏可选「← 返回总览」或「返回官网」。 |
| 同一输入框的三路分流 | 俊钦处理事务，齐镁处理专项服务，M0-06 处理开放问答。语言设置、专项历史与记忆仍归齐镁。 | 右下角雪鸮继续使用俊钦原对话入口。门户只传本人会话，不传演示绑定码。 |
| 视觉风格 | 采用「学院年鉴 · 轻白沉浸融合版」。主画布和 AI 正文底色为纯白 `#FFFFFF`，侧栏、结构化卡片为浅纸色 `#FAF8F2`。 | 墨绿 `#123F36` 识别品牌和主操作，砖红 `#A23D2C` 强调重点。样式限定在管家视图，官网与个人中心沿用原样。 |
| 隐私与降级 | 心理陪伴严格执行双不可见。浏览器语音仅在 localhost 或 HTTPS 等安全上下文且有识别能力时启用。 | 不渲染情绪标签、分数、风险等级、内部通知或预警徽章。公网 HTTP 80 提示改用文字，保持 CVM 443 不变。 |

## 3. 接口、身份与状态归属

浏览器只向当前站点请求。统一网关 8000 按路径转发，8001、8006 均为上游端口。登录后的请求携带 `X-Session-Token`，禁用缓存和重定向。统一响应 `{code,message,data}` 仅在 HTTP 成功且 `code=0` 时取 `data`。下表字段均从该层开始，`data.progress` 等指业务对象内的下一层。

正式学生须具备 `role_code=student` 和 `can_enter_student_center=true`。菜单与动作按 `visible_modules`、`capabilities` 裁剪，缺少 M4 时回落到授权台账。各服务复核本人身份及数据归属。齐镁共享鉴权需启用 `QIMEI_SHARED_AUTH_ENABLED=true`，联调使用 `MOCK_BASE_SERVICES=false`，俊钦 `DEMO_ENABLED=false`。齐镁拒收模拟身份及与本地档案不符的身份。门户不自行拼接学生编号。

### 3.1 齐镁 8006

以下是 `api.js` 对 `/api/qimei` 开放的完整方法与路径组合。表中的 `{id}` 只接受十进制数字。查询参数不改变路径权限。管理、运营、Dify 演示和其他未列出路由一律不放行。

| 方法与相对路径 | 请求 | 响应及界面用途 |
| --- | --- | --- |
| GET `/chat/language` | 可选 `language` | `language`、`options[].code/name/native`、`ui.welcome/placeholder/suggestions/language_label/notice`。初始化及切换界面。 |
| GET `/chat/popular-questions` | 无 | `items: string[]`、`days=30`，只使用公开标准问法辅助排序或补齐。 |
| GET `/chat/sessions` | 无 | `items[].id/title/update_time/create_time`、`total`。按本地日期分组和搜索。 |
| GET `/chat/sessions/{id}/messages` | 本人会话 ID | `session.id`、`messages[].id/role/content/intent/create_time`。按原文恢复，历史助手消息的 `id` 即反馈所需编号。此接口未返回完整实时卡片。 |
| POST `/chat/messages` | `content` 去首尾空白后 1–2000 字，`language`，续聊带 `session_id` | 保存 `session_id`，展示 `reply`，按 `intent`、`data`、`actions` 选卡；`message_id` 用于反馈。关怀场景只提取安全字段。 |
| POST `/chat/feedback` | `message_id`、`rating` 为 1 或 -1，`comment` 可选 | 返回 `id/message_id/rating`，同一学生对同一回复可更新评价。 |
| GET `/chat/memories` | `status=active`、`proposed` 或 `all` | `items[].id/content/status`、`total`，分别对应生效中、待确认、全部。 |
| POST `/chat/memories/{id}/confirm` | 候选 ID | 返回更新后的记忆，`status=active`。 |
| POST `/chat/memories/{id}/reject` | 候选 ID | 返回 `status=rejected`，该候选不生效。 |
| POST `/chat/memories/{id}/correct` | 生效中记忆，`content` 规范化后 2–200 字，`confirmed` 为布尔值 | 先传 `false`，展示返回的 `content`。核对后再传 `true`，检查 `confirmed` 与 `supersedes_id`。内容变更后须重新预览。 |
| DELETE `/chat/memories/{id}` | 单条 ID，二次确认 | 默认软删除，返回 `status=deleted`，保留审计痕迹。 |
| DELETE `/chat/memories` | 核对清空范围并二次确认 | 返回删除数量 `memories/summaries`。永久清空本人所有长期记忆与会话摘要，保留聊天原文。 |
| GET `/chat/handovers` | 无 | 预留本人主动转人工查询，`items[].handover_id/status/dispatch_status/is_mock`。通知送出、接单、结案分别判断，无独立侧栏菜单。 |
| GET `/academic/deadlines` | 当前学生 | `items[].title/deadline/days_left/status_label` 等，供概览和学业截止日页使用。 |
| GET `/progress` | 当前学生 | `items[].target_school/target_major/stage_label/stage_index/stage_total/progress_detail/deadline` 等，供概览和申请进度页使用。 |

### 3.2 俊钦 8001

台账路径以 `#student/` 开头，以下接口均以 `/api/junqin` 为前缀。原有表单的权限、核对和提交步骤继续生效。

| 入口 | 接口 | 对齐要点 |
| --- | --- | --- |
| 主入口 | GET `/auth/me`，跨服务 POST `/auth/verify-context` | 前者复核学生资格，后者供服务端校验统一会话。 |
| `overview` 总览 | GET `/todos`、GET `/notifications` | 只展示本人可见待办及通知，屏蔽心理预警类记录。另按 M4 权限读取 8006 截止日和进度。 |
| `leave` 请假 | GET、POST `/leave/requests`，POST `/leave/requests/{id}/cancel`、`/leave/requests/{id}/return` | 可按 `status` 筛选。新建核对 `leave_type/start_time/end_time/reason` 和北京时间，带 `idempotency_key`。撤销、销假带 `version`。 |
| `feedback` 投诉与反馈 | GET、POST `/feedback/tickets`，POST `/feedback/preview`、`/feedback/tickets/{id}/supplement`、`/feedback/tickets/{id}/rate` | 用 `ticket_type/content` 预览 `summary/category`，确认后带幂等键正式提交，以最终回执为准。补充说明或满意度评分带 `version`。 |
| `scores` 成绩 | GET `/scores` | 只读 `course_name/semester/score/credit/remark`。无学生改分操作。 |
| `academic`、`progress` | 使用上表 8006 的两项 GET | 失败可单独重试。不会把申请阶段或学业状态写回主对话。 |

### 3.3 各条 Dify 链路

| 入口 | 请求方向 | 会话和安全边界 |
| --- | --- | --- |
| 管家专项服务 | 门户 → 8000 → POST `/api/qimei/chat/messages` | 学业考务、申请进度、心理陪伴、海外生活、转人工和工具查询发 `content/language/session_id`。语言、历史、评价和记忆沿用 3.1。 |
| 管家自然对话 | 门户 → 8000 → POST `/api/junqin/portal/butler/chat` → 8003 M0-06 | 闲聊、留学规划及开放问题发 `query/language/conversation_id/client_history`，读取 `answer/conversation_id/source`。 |
| 管家业务对话 | 门户 → 8000 → POST `/api/junqin/portal/chat` | 发 `query`、本链路的 `conversation_id` 和上轮 `pending_action`。读取 `answer/source/followups/pending_action`。这些消息不写入齐镁会话。 |
| 右下角雪鸮 | `companion.js` → POST `/api/junqin/portal/chat` → `[V1] M0-05 前置鉴权与服务路由` → `[V1] M4-01 学生服务` | 传 `query` 和独立的 `conversation_id`。沿用学生流程、权限过滤和本地降级；不会把管家的记忆或聊天记录复制过去。 |
| 投诉摘要 | 8001 表单预览及提交 → `[V1] M4-03 投诉摘要与分类` | 无状态摘要。按 `summary_source` 区分 Dify 与本地规则，预览不算提交。 |
| 齐镁隔离演示 | 演示端申请 `/api/qimei/chat/dify/bindings`，`[V1] M4 学生智能助手` 反向调用 `/api/qimei/chat/dify/messages` | 仅演示链路使用 `binding_code`。不传门户令牌，不与官网激活、正式聊天混用。两个路径都不在门户白名单。 |

**如何接续。** `chatPath()` 优先处理待补充、待确认和有后续事项时的「继续」，以及请假、销假、撤销、反馈工单、成绩查询。其余先匹配专项意图。例如「伦敦天气」交给齐镁，「今天天气不错，随便聊聊吧」和「去新加坡读研一般要准备哪些材料？」交给自然对话。三个会话编号独立。雪鸮和管家共用同一登录会话时只保留最新办理草稿。

**专项接续。** 齐镁正常返回的 `reply` 含「没有可核实的当期资料」「暂时没有可核实的答案」「请提供一个明确城市」时，前端用原问题、所选语言和最近六轮可用问答请求自然对话，只显示接续后的答案。关怀、危机、转人工和高危回复保留原内容与卡片，已识别的关怀轮次不带入模型历史。网络错误不会触发转发。齐镁侧栏仍只保存其自身消息，可能保留原模板。切换或新建会话时清空 `butlerConversation`。

**模型边界。** 8001 校验正式学生身份，只提取姓名、学校、专业、年级、留学国家。向 `POST /api/lvqing/llm/invoke` 发送 `scene=student_butler`、`student_<用户编号>`、消息列表及可选会话编号，允许模型降级，超时 45 秒。去掉推理文本后无有效回答时尝试可选的 Dify Chatflow，再回落到本地提示。自然对话提供建议，不执行写操作或虚构私人记录、实时费用和日期。

### 3.4 企微免密直达

已绑定学生通过 `/portal/?wecom_ticket=<一次性票据>#student/butler` 进入管家。请假、反馈、成绩及默认入口分别落在 `#student/leave`、`#student/feedback`、`#student/scores`、`#student/overview`。潜客进入 `/portal/#account`，员工进入 `/workbench/` 下的 `#manage/leave`、`#manage/feedback`、`#manage/scores`、`#assistant` 或 `#today`。旧 H5 办理链接由企微服务转换。

页面先清理地址栏查询参数，保留片段，再调用 `POST /api/junqin/wecom/h5-bridge/exchange`。票据 120 秒内限用一次，后端重新核对绑定和权限。失效时从企微获取新卡片。部署前确认公网入口支持两个真实页面、静态资源和所需业务 API，原 H5 演示白名单不足。

## 4. 交互和安全细则

### 4.1 欢迎、导航与会话

顶栏依次放侧栏开关、书本品牌标记与「镁学 AI 留学管家」、「← 返回总览」、当前语言原生名和「返回官网」。欢迎态居中显示当前语言的标题和五个场景的一句话说明。雪鸮收敛到页面边缘，收起问候气泡。桌面和 390×844 均须确认输入区、麦克风与发送按钮不被遮住。

管家内雪鸮沿底栏横向展开，离开后恢复原站位置和环形菜单。会话编号、界面语言、已展示的卡片和草稿只在本次学生中心页面内存中保留，供往返台账时恢复。退出中心、刷新或切换身份后不复用这份状态，侧栏只恢复齐镁保存的历史。新建或切换历史会话时，如有办理中的事项，先向俊钦发送取消。

侧栏默认关闭，手机展开时使用遮罩抽屉。仅保留下列五项。

1. **新建对话**停止当前语音，清除当前会话视图并显示欢迎态，不删除服务器历史。
2. **搜索历史会话**即时过滤本地标题和可用摘要，不把搜索词发送给模型。
3. **历史记录**依次读取 `update_time`、`updated_at`、`create_time`，按浏览器本地日历划分今天、昨天、最近七天、更早。点选会话后读取本人消息，忽略过期请求结果。
4. **我的记忆**打开管理对话框。候选可确认或拒绝，生效内容可更正。单条删除与清空全部均须二次确认，明确说明是否影响原始聊天。
5. **个人设置**同步语言，解释语音外部处理和安全上下文，折叠列出有权限的六个台账链接。业务入口不占用独立侧栏菜单。

### 4.2 消息阅读与业务卡片

**聊天办理。** 发送「我要请假」后，`collecting` 只显示下一项追问，例如「请问要请病假、事假还是紧急请假？」。即使 `source=dify`，追问也按服务端草稿缺项生成。补齐后，`awaiting_confirm` 在消息内显示 `summary`、`fields`、`confirm_hint` 和「确认执行」「取消」。`confirmation.js` 将点击转成同名消息，附原卡片回传。仅最新卡片可操作。确认由服务端校验版本、权限和业务条件，按业务规则执行审计。超过 5 分钟或收到 HTTP 409 时重新核对。401 时重新登录。

用户发言右对齐，使用轻纸色气泡和墨绿文字。助手标记与名称左对齐，正文直接在白底排版。Markdown 按段落、粗体、斜体、行内代码、围栏代码、有序及无序列表、管道表格和链接生成 DOM。原始 HTML 一律作为文本处理，不拼入 `innerHTML`。代码与宽表格在各自容器横向滚动。只允许 `https:`、`http:` 和 `#` 链接，外链设置 `target="_blank"` 与 `rel="noopener noreferrer"`。

助手正文下可复制，成功显示「已复制」两秒。点赞、点踩只对有真实数字消息 ID 的助手回复启用。请求期间防止连点，成功后显示选中态。失败时不伪造回执。

| 数据线索 | 展示规则 |
| --- | --- |
| `intent`、`items`、`applications`、`stages`、`progress` | 结合申请语义及学校、阶段字段识别时间线，避免把生活知识列表误作申请进度。 |
| `deadlines`、`tasks`、`reminders`、`events` | 列出真实日期、考试或待办名称及可用状态。按当前消息保留多意图结果和后续选择。 |
| `materials`、`document`、`fees`、`charges` | 按数据展示材料状态、文书片段或费用明细，无数据不占位。预览不触发确认、付款或业务写入。 |
| `suggestions`、`resources`、`notice` | 仅提取温和的支持信息，追问留在对应回复内。禁止展示 `risk`、内部分类、心理标签或分数，不能把整包响应序列化展示。 |
| `data.forum_recommendations` | 展示公开的同学社区推荐，不打开未接入的私信或运营页面。 |
| `actions` | 只映射已知站内目标，不直接跟随后端 URL。`/qimei/?view=academic` 和 `progress` 对应同名台账；`leave`、`feedback`、`scores` 分别对应请假、投诉、成绩。对 `life`、`upsell` 等无二级页的动作，留在对话中引导继续咨询。 |

所有卡片均按需出现。对未知字段、无权限入口或不可信动作不生成业务控件。隐私字段、令牌、密钥和异常堆栈不出现在提示或复制内容中。AI 写操作仍须由责任服务完成独立审计和落库，门户不以聊天意图或模型输出代替授权。

### 4.3 输入、加载与滚动

- 输入框正上方始终为三枚带线性 SVG 的常问胶囊。优先采用当前语言的 `ui.suggestions`，参考公开热问语义排序、补齐和去重。手机横滑，保持一行。选用常问问题时会先取消进行中的办理，再填入草稿，原稿非空时提示「输入框已有草稿，是否替换为该问题？」并提供「替换」「保留草稿」。
- 输入区下方保留 AI 与隐私提示。发送期间限制重复提交，等待时显示三点呼吸动画。失败保留草稿，允许核对后重试。超时且涉及提交时先检查业务记录，避免重复办理。
- 新消息以 150–250 ms 淡入，尊重系统减少动态效果设置。更新前检查阅读位置，距底部超过 100 px 时保持原位置，显示「返回最新消息 ↓」。仅在底部附近或用户主动返回时跟随最新消息。

### 4.4 语言和语音

切换语言时重新获取 `GET /api/qimei/chat/language?language=<code>`，以返回的 `options`、`ui` 为准。同步刷新欢迎语、占位、三枚问题、按钮、状态和错误提示。后续消息传 `language`，继续携带原 `session_id`。不刷新页面、不清历史、不丢草稿、不强制翻译历史消息。界面支持十种语言，具体回复语言以服务端 `reply_language` 为准。

| 服务代码 | zh | en | de | fr | ja | ko | es | it | pt | ru |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 语音 BCP-47 | zh-CN | en-US | de-DE | fr-FR | ja-JP | ko-KR | es-ES | it-IT | pt-PT | ru-RU |

麦克风放在发送按钮左侧。开始前告知浏览器可能使用外部识别服务，用户主动开始后才申请权限。门户不默认录音、不后台监听、不保存音频。识别结果只写入可编辑草稿，发送由学生决定。

| 状态 | 进入条件与处理 |
| --- | --- |
| `idle` 待机 | 尚未开始，或取消后恢复录音前的草稿。 |
| `requesting` 请求权限 | 用户同意开始，保存录音前草稿，设置当前语言。 |
| `listening` 正在聆听 | 浏览器开始识别，显示声波和停止、取消操作。 |
| `recognizing` 正在识别 | 中间结果实时回填，在原稿基础上更新当轮文字。 |
| `done` 识别完成 | 主动停止或正常完成，保留文字供修改，不自动发送。 |
| `no_speech` 未检测到声音 | 提示重试或改用键盘。 |
| `denied` 权限被拒绝 | 提示麦克风权限被拒绝，不循环申请。 |
| `unsupported` 不可用 | `window.isSecureContext` 不成立，或缺少 `window.SpeechRecognition` 与 `window.webkitSpeechRecognition`，提示原因并保留文字输入。 |

新建、切换会话或语言、离开管家、`pagehide`、`signal.abort` 都要结束识别。旧回调不得写进新会话。标准识别替身限单测与验收使用，不在业务代码中生成假语音结果。

## 5. 六张高保真原型图索引

以下是验收归档位置。六张图均待后续 Playwright 实机生成，当前仅有[归档说明](./prototypes/README.md)。截图不能代替鉴权、真实语音和业务写入验收。

| 文件 | 验收画面 |
| --- | --- |
| [01_welcome.png](./prototypes/01_welcome.png) | 欢迎态、默认收起的侧栏、三枚问题和雪鸮位置。 |
| [02_chat_cards.png](./prototypes/02_chat_cards.png) | 白底回答、进度或考务卡片、复制及评价操作。 |
| [03_sidebar_memory.png](./prototypes/03_sidebar_memory.png) | 五项侧栏、历史分组和记忆管理弹窗。 |
| [04_voice_listening.png](./prototypes/04_voice_listening.png) | 语音聆听、动态声波、停止和取消。 |
| [05_language.png](./prototypes/05_language.png) | 语言选择、切换后的界面及保留的草稿。 |
| [06_mobile_chat.png](./prototypes/06_mobile_chat.png) | 390×844 单行胶囊、输入区和雪鸮互不遮挡。 |

## 6. 联调依据与交付范围

以仓库根目录为准，运行与回归详见 `docs/模块功能使用说明/M0-05_系统集成适配层与统一网关_使用说明.md` 第 2、3.7、8、9 节。真实服务、浏览器录音及六张截图分别记录验收结果。本次复用现有数据库表和 Dify 配置，未修改其他成员代码。

| 只读参考 | 核对内容 |
| --- | --- |
| `docs/模块功能使用说明/M4-02-04-10_学生智能助手多语言与统一回复模板_使用说明.md` | 十语种配置、反馈与隔离演示链路 |
| `docs/模块功能使用说明/M4-02-04-10_学生智能助手记忆与上下文_使用说明.md` | 记忆状态、上下文、删除范围和外部模型边界 |
| `docs/模块功能使用说明/M4-02-04-10_学生留学服务五大痛点透明化_使用说明.md` | 共享登录、可验证进度、通知与真实环境条件 |
| `backend/qimei_service/routers/chat.py`、`backend/qimei_service/services/` | 端点、请求类型、返回字段与状态变化 |
