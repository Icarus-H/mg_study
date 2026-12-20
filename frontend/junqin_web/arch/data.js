// 展示发布清单与仓库 DSL 的字段名，不携带会话或工作流凭据。
export const groups = ['全部', '公共底座', '客服端', '学生端', '员工端'];
const chat = 'advanced-chat';
const flow = 'workflow';
const business = {
  pipeline: '会话与原文 → 权限裁剪与规则快通道 → 提取主意图和待办动作 → 合并规则与模型结果 → 校验置信度、队列与槽位 → 后端复核权限并办理 → 核对回执',
  input: 'session_token, role_code, query, permissions_json, intent_queue, active_slot, preview_action',
  output: 'answer, intent_queue, active_slot, preview_action',
  callback: '/api/junqin/internal/dify/execute',
  resources: '意图模型按发布配置绑定。写操作还需后端确认和独立审计。'
};

function app(key, id, group, mode, owner, title, details) {
  return {key, id, group: groups[group], mode, owner, title, ...details};
}

export const apps = [
  app('audit', 'd653a4bd-ae28-4644-908e-12e5b50f43ff', 1, flow, '俊杰', 'M0-04 操作审计与 AI 日志', {
    pipeline: '整理审计输入 → 独立审计模型 → 结果规范化 → 返回判定',
    input: 'module_name, action_type, audit_model, primary_model, payload_json, operator_id, target_table, target_id, keywords, context_text, rule_version, confidence_threshold, request_id',
    output: 'audit_result, audit_status, code, audit_model',
    resources: 'deepseek-v4-flash 独立复核。8005 写 ai_audit_log，仅 approved 放行。',
    entry: '/api/junjie/audit/check'
  }),
  app('auth', '9cb330af-513a-4bd0-8750-e2d536353897', 1, flow, '俊钦', 'M0-05 统一鉴权工具', {
    tool: 'junqin_auth_verify_v1',
    pipeline: '会话与所需动作 → 构建校验请求 → 统一身份上下文 → 提取身份、授权与安全档案',
    input: 'session_token, required_permission, include_profile',
    output: 'authorized, user_id, student_id, role_code, real_name, permissions_json, basic_profile_json, profile_summary_json, fallback_message',
    callback: '/api/junqin/auth/verify-context',
    resources: '无需模型或知识库。仅返回脱敏档案和授权摘要。'
  }),
  app('route', '5f8291a9-73de-4d4e-bff0-26c219e23ec4', 1, chat, '俊钦', 'M0-05 前置鉴权与服务路由', {
    pipeline: '工作台会话 → 构建验签请求 → 后端复核会话 → 验证身份并隔离会话 → 选择可见入口 → 学生服务 / 企业综管 → 保存队列、槽位与待确认动作 → 回复',
    input: 'session_token, sys.query',
    output: 'answer（会话内保存 intent_queue, active_slot, preview_action）',
    callback: '/api/junqin/internal/dify/verify-session',
    resources: '发布工具 junqin_auth_verify_v1、junqin_student_v1、junqin_enterprise_v1。仓库路由通过 HTTP 验签，鉴权工具单独提供给各端复用。'
  }),
  app('fallback', '04eef97c-7b0e-4288-a011-1915e2043d14', 1, chat, '吕庆', 'M0-06 模型降级基类', {
    pipeline: '用户输入 → 主模型 → 直接回复，异常时转备用模型 → 备用模型回复',
    input: 'sys.query', output: 'answer',
    resources: '仓库主备节点均标为 deepseek-v4-flash，演示前核对实际供应商与故障切换配置。'
  }),
  app('cs', 'aef67344-d313-4b30-8c4c-0cb962bcb9ef', 2, chat, '吕庆', 'M2-04 智能客服意图与知识问答', {
    pipeline: '提取当前主问题 → 清洗主问题 → 意图分类主模型 / 备用模型 → 提取最终分类标签 → 意图统一分流 → 知识检索或日常闲聊 → 答复',
    input: 'sys.query', output: 'answer',
    entry: '/api/junqin/portal/chat',
    resources: '分类主模型 deepseek-v4.1-flash，备用 deepseek-v4-flash。业务与政策检索 5 份知识库，常见问题分支复用其中 3 份。'
  }),
  app('student', 'a4a06680-9172-4cf4-86d5-0214c68b59ed', 3, flow, '俊钦', 'M4-01 学生服务', {
    ...business, tool: 'junqin_student_v1'
  }),
  app('complaint', '0d649515-7654-41c8-bef7-8f481f247b98', 3, flow, '俊钦', 'M4-03 投诉摘要与分类', {
    pipeline: '投诉表单 → 提炼诉求并分类 → 校验四类与摘要格式 → 返回结果',
    input: 'content', output: 'summary, category',
    resources: '无状态摘要模型按发布配置绑定。工单由 8001 确认后办理。'
  }),
  app('assistant', '26673620-791e-49dc-9bbb-0eb32b42afde', 3, chat, '齐镁', 'M4 学生智能助手', {
    pipeline: '检索公开知识库 → 封装本轮对话 → 调用齐镁对话接口 → 解析齐镁回复 → 二次审核模型 → 清理审核输出 → 回复学生',
    input: 'binding_code, language, sys.query', output: 'answer',
    callback: '/api/qimei/chat/dify/messages',
    resources: '公开知识库与 deepseek-v4-flash 二次审核。心理预警与风险评估不向学生返回。'
  }),
  app('enterprise', '9b7c3475-c068-490a-bd74-29febccacebd', 4, flow, '俊钦', 'M3-08 企业综管', {
    ...business, tool: 'junqin_enterprise_v1'
  }),
  app('todo', '26cd84ea-3543-4e0d-b4e0-4396d86a32a1', 4, flow, '文浩', 'M3-10 待办提醒调度', {
    pipeline: '选择预览或正式执行 → 筛选到期事项并按负责人汇总 → 区分预览、空批次与入队结果',
    input: 'mode, todo_type', output: 'status, result_json',
    callback: '/api/wenhao/reminders/run', resources: '按到期时间与负责人调度，无需模型。预览不发送。'
  }),
  app('profile', '65d69b77-3598-47a3-8332-dc78c066c726', 4, flow, '泽楠', 'EX-02 客户画像抽取', {
    pipeline: '整理抽取输入 → 信息抽取模型 → 结果规范化',
    input: 'text, fields_hint', output: 'extraction_result, extraction_model',
    resources: 'deepseek-v4-flash 抽取字段。规则匹配与写前审计由后端衔接。'
  }),
  app('notify', 'bb67bff2-18bb-4b08-a0a6-fc977a5c52b6', 1, flow, '文浩', 'M0-08 通知中心', {
    pipeline: '校验事件与接收人 → 调用统一发送服务 → 解析各渠道回执',
    input: 'payload_json', output: 'status, result_json',
    callback: '/api/wenhao/notify/send', resources: '按事件与收件人幂等投递，无需模型或知识库。'
  })
];

export const difyLanes = [
  ['会话与任务', 'route', 'todo', 'cs', 'assistant', 'fallback'],
  ['工具与处理', 'auth', 'student', 'enterprise', 'profile', 'complaint', 'knowledge'],
  ['公共能力', 'audit', 'notify', 'classify', 'models']
];

// 虚线表示发布工具关联或通过业务服务衔接，不暗示 DSL 中有直接调用。
export const difyEdges = [
  ['route', 'auth', '发布鉴权工具'], ['route', 'student'], ['route', 'enterprise'],
  ['student', 'audit', '写前复核'], ['enterprise', 'audit', '写前复核'],
  ['profile', 'audit', '画像写入前复核'], ['complaint', 'audit', '工单写前复核'],
  ['todo', 'notify', '到期提醒'], ['enterprise', 'notify', '审批回执'],
  ['cs', 'knowledge'], ['assistant', 'knowledge'], ['cs', 'classify'],
  ['fallback', 'models'], ['audit', 'models']
];

export const resources = {
  knowledge: {title: '知识库与 RAG', note: '客服 5 份 · 学生公开库', owner: '吕庆、文浩、齐镁',
    api: '知识检索 / 检索公开知识库', duty: '按问题召回业务政策、FAQ 或学生公开材料。', guard: '各应用独立授权，不检索私密学生档案。'},
  classify: {title: '意图分类模型', note: '主模型与备用模型', owner: '吕庆',
    api: 'deepseek-v4.1-flash / deepseek-v4-flash', duty: '主问题分类后统一分流。', guard: '拆分失败时提示补充，不直接执行写操作。'},
  models: {title: '模型资源', note: '主备切换与独立审计', owner: '吕庆、俊杰',
    api: 'qwen-plus / deepseek-v4-flash', duty: '主模型处理业务，独立副模型复核写入请求。', guard: '审计与业务模型须独立，分类备用模型另行配置。'}
};

export const lanes = [
  ['接入多端', 'portal', 'work', 'wechat', 'arch'],
  ['统一网关', 'gateway'],
  ['FastAPI 微服务', 'junqin', 'zenan', 'lvqing', 'wenhao', 'junjie', 'qimei'],
  ['Dify [V1] 编排', 'common', 'customer', 'pupil', 'staff', 'rag'],
  ['数据与模型', 'db', 'pool']
];

function web(title, api, duty, guard, key) {
  return {title, api, note: api, duty, guard, owner: '俊钦', href: api, icon: key};
}
function service(title, owner, port, api, duty, guard, story) {
  return {title, owner, note: owner, port: ':' + port, api, duty, guard, story};
}
function bundle(group, count, duty, guard, api) {
  const title = groups[group];
  const owners = apps.filter(a => a.group === title).map(a => a.owner);
  return {title, group: title, count, note: duty, duty, guard, api, owner: [...new Set(owners)].join('、'), icon: 'flow'};
}

export const nodes = {
  portal: web('官网门户', '/portal/', '项目咨询、活动报名与学生中心。', '潜客仅用浏览器记忆，正式学生手动进入学生中心。', 'globe'),
  work: web('员工工作台', '/workbench/', '客户跟进、审批与报表。', '按可见模块和能力裁剪入口，后端复核数据归属。', 'screen'),
  wechat: web('企微助手与 H5', '/wechat_app/', '企微回调、快捷办理和移动表单。', '回调验签解密，H5 单次票据限时兑换。', 'phone'),
  arch: web('架构全景页', '/arch/', '查看系统依赖、发布画布与业务步骤。', '静态示意图不读取用户资料和实时运行状态。', 'map'),
  gateway: {title: 'Gateway', owner: '俊钦', port: ':8000', icon: 'hub',
    note: '路由分发 · 静态托管', api: '/api/{member}/* · /health',
    duty: 'CVM :80 经回环隧道连接网关。Dify :8080 走独立隧道，直接到控制台。',
    guard: '默认只开放企微三个前缀。公网网页需显式开启，业务权限由各服务复核。', href: '/health'},
  junqin: service('鉴权与综管','俊钦',8001,'/api/junqin/auth/verify-context','复核身份，处理企微、学籍、请假与投诉。','会话与行级权限双重校验，关键操作先预览。',3),
  zenan: service('客户研判','泽楠',8002,'/api/zenan/write-ops/preview','抽取画像，匹配产品并跟进意向。','隐藏原始评分和负向标签，联系方式掩码。',4),
  lvqing: service('客服与模型','吕庆',8003,'/api/lvqing/events/{id}/register','客服问答、模型降级与活动报名。','价格以实库为准，报名需用户确认。',0),
  wenhao: service('通知与待办','文浩',8004,'/api/wenhao/notify/send','分发通知、调度待办，维护 FAQ 与质检。','幂等投递，按接收人隔离回执。',6),
  junjie: service('审计与报告','俊杰',8005,'/api/junjie/audit/check','写前独立审计、组织管理与智能报告。','保留审计记录，仅明确批准后写入业务表。',2),
  qimei: service('学业与关怀','齐镁',8006,'/api/qimei/academic/deadlines','学业截止日、申请进度与心理关怀。','拒绝演示上下文，学生不可见心理预警。',7),
  common: bundle(1,4,'鉴权、审计与通知等','复核身份，审计模型独立。','M0-04 / 05 / 06 / 08'),
  customer: bundle(2,1,'意图识别与知识问答','回答须有依据，副意图需接续。','M2-04'),
  pupil: bundle(3,2,'学生服务与智能助手','学生仅能访问本人获授权的服务。','M4-01 / M4'),
  staff: bundle(4,5,'综管、画像与提醒等','按角色分流，写前预览并审计。','M0-05 / M3-08 / EX-02 / M4-03 / M3-10'),
  rag: {...resources.knowledge, group: '全部', icon: 'book'},
  db: {title: 'MySQL 8.0', note: 'education_service_int', extra: '126 表 · 0 物理外键', icon: 'database',
    owner: '六服务各表负责人', api: 'ai_audit_log · todo_item', duty: '保存联调业务记录、通知与审计日志。', guard: '由服务端维护逻辑关联，限定表归属及行级权限。', story: 2},
  pool: {...resources.models, title: '独立模型池', note: 'qwen-plus', extra: 'deepseek-v4-flash', icon: 'chip', story: 2}
};

const services = lanes[2].slice(1);
export const edges = [
  ...lanes[0].slice(1).map(key => [key, 'gateway']),
  ...services.map(key => ['gateway', key]),
  ...services.map(key => [key, 'db']),
  ['junqin','common'], ['junqin','pupil'], ['junqin','staff'], ['junqin','customer'],
  ['zenan','staff'], ['lvqing','customer'], ['lvqing','common'], ['wenhao','common'],
  ['wenhao','staff'], ['junjie','common'], ['qimei','pupil'],
  ['common','pool'], ['customer','pool'], ['pupil','pool'], ['staff','pool'],
  ['lvqing','rag'], ['wenhao','rag'], ['qimei','rag']
];

export const chains = [
  {name: '潜客咨询与活动报名', steps: [
    ['接入端','官网 · 镁学助手','/portal/','同时咨询学费并申请报名','游客和潜客进入客服流程，员工转工作台。'],
    ['服务','俊钦 :8001 → 吕庆 :8003','POST /api/junqin/portal/chat','query、entry_intent、client_history','按需注入实库项目、价格、活动场次与余位，缺失信息待核实。'],
    ['编排','[V1] M2-04','清洗主问题 → 主备分类 → 统一分流 → 知识检索','主问题、分类标签、知识片段','先答学费，再引导确认报名，不承诺底价。'],
    ['接入端','官网 · 浏览器记忆','memory_mode = browser','answer、conversation_id、近期问答','选择场次并核对姓名和联系方式，确认后才提交。'],
    ['服务','吕庆 :8003','POST /api/lvqing/events/{id}/register','customer_name、contact_info','按回执显示已报名或候补顺位。']
  ]},
  {name: '双通道学籍激活', steps: [
    ['接入端','官网 · 潜客个人中心','/portal/#account/activate','P1 绑定码，或学号与手机号','仅已登录的 prospect 可激活。'],
    ['服务','俊钦 :8001','POST /api/junqin/portal/activate-student','binding_code 或 student_no + phone','先传 preview_only=true，核验归属并展示学籍，不写库。'],
    ['接入端','官网 · 学籍确认','核对后再次提交','相同学籍信息、preview_only=false','用户显式确认，后端再次核验并锁定记录。'],
    ['存储','MySQL · 俊钦','sys_user → student_info → sys_auth_session','user_id、student_id、role_code','事务升级为 student，核销适用的激活记录，吊销旧潜客会话。'],
    ['接入端','官网 · 正式学生','/portal/#student','新会话、可见模块与操作权限','更新登录态后留在官网，由学生手动进入学生中心。']
  ]},
  {name: '请假审批与写前审计', steps: [
    ['服务','俊钦 :8001','POST /api/junqin/leave/requests','leave_type、start_time、end_time、reason','校验学生身份，创建前审计，交班主任审批。'],
    ['服务','俊钦 :8001 · 工作台','POST /api/junqin/leave/requests/{id}/preview','version、status、approval_comment','核对审批范围，生成与会话和审批内容绑定的预览。'],
    ['服务','俊钦 :8001','POST /api/junqin/leave/requests/{id}/approve','原审批内容、preview_token','老师二次确认，校验版本并消费一次性预览凭据。'],
    ['编排','俊杰 :8005 · [V1] M0-04','POST /api/junjie/audit/check','primary_model、audit_model、audit_status、audit_log_id','独立副模型 deepseek-v4-flash 审核并记录 ai_audit_log，仅 approved 且模型独立、日志有效时放行。'],
    ['存储','MySQL · 俊钦','更新 student_admin_service','审批状态、审批人、意见与版本','业务变更和通知任务同事务提交，审计未通过则阻止变更。'],
    ['服务','文浩 :8004 · M0-08','POST /api/wenhao/notify/send','user_id、title、content、channels、idempotency_key','真实模式下提交后投递，重试复用幂等键。']
  ]},
  {name: '企微自然语言路由', steps: [
    ['接入端','企业微信 · 自建应用','POST /api/junqin/wecom/callback','加密消息、签名、时间戳、随机数','密文送达回调入口。'],
    ['网关','CVM :80 → 隧道 :18000','反向 SSH → Gateway :8000','原始回调路径、查询参数与消息体','仅按站点白名单转发，隧道只监听回环地址。'],
    ['服务','俊钦 :8001','企微回调验签与解密','发送人、消息类型、自然语言问题','拒绝无效回调，按绑定账户和允许的流程分流。'],
    ['编排','[V1] M0-05 前置鉴权与服务路由','构建验签请求 → 后端复核会话','当前会话、角色、intent_queue、active_slot','仓库 DSL 通过 /api/junqin/internal/dify/verify-session 复核并隔离会话。'],
    ['编排','[V1] M0-05 统一鉴权工具','junqin_auth_verify_v1','authorized、role_code、permissions_json','独立工具通过 /api/junqin/auth/verify-context 复核权限，绑定以发布画布为准。'],
    ['编排','[V1] M4-01 / M3-08','junqin_student_v1 / junqin_enterprise_v1','问题、允许动作、待续意图与待确认动作','按角色二选一，后端复核行级权限，写操作须确认。']
  ]},
  {name: '意向客户画像与双不可见', steps: [
    ['接入端','工作台 · 授权员工','/api/zenan/sources/text 或 /api/zenan/sources/file','录入文本或文件、来源编号','仅使用获授权的客户资料。'],
    ['服务','泽楠 :8002','POST /api/zenan/extraction/extract','text 或 source_id','校验来源，标记缺失和歧义字段。'],
    ['编排','[V1] EX-02 客户画像抽取','整理输入 → 信息抽取 → 结果规范化','text、fields_hint → extraction_result、extraction_model','抽取结果仅作候选，存疑内容交由员工复核。'],
    ['服务','泽楠 :8002','POST /api/zenan/profile/engine/evaluate','fields、evidence、product_lines','按规则匹配产品，报价以配置为准。'],
    ['服务','泽楠 :8002 · M3-12','/api/zenan/write-ops/preview → /confirm','变更内容、request_id、确认信息','展示变更并二次确认，写前审计通过才执行。'],
    ['接入端','工作台 · 客户列表','GET /api/zenan/leads','可见客户字段、掩码手机号与邮箱','客户和普通销售均不可见原始权重评分与负向标签。']
  ]},
  {name: '投诉分类与工单闭环', steps: [
    ['接入端','官网 · 学生中心','/portal/#student','ticket_type、content、附件','学生填写本人诉求，先请求预览。'],
    ['服务','俊钦 :8001','POST /api/junqin/feedback/preview','投诉正文、当前学生身份','校验学生身份，预览阶段不创建工单。'],
    ['编排','[V1] M4-03 投诉摘要与分类','提炼诉求 → 校验四类与摘要格式','content → summary、category','仅返回摘要和分类，降级时标明本地来源。'],
    ['服务','俊钦 :8001','POST /api/junqin/feedback/tickets','确认后的正文、类型与 idempotency_key','学生核对预览后提交，后端重新摘要并执行写前审计。'],
    ['存储','MySQL · 俊钦','写入 student_feedback_ticket','assignee_id、due_time、category、summary_source','按学籍派给班主任，幂等去重并入队通知。'],
    ['服务','俊钦 :8001 · 师生两端','PATCH /api/junqin/feedback/tickets/{id} → POST …/{id}/rate','solution、status、version、satisfaction','有权老师回复，学生仅可评价自己的已处理工单。']
  ]},
  {name: '超时扫描与待办催办', steps: [
    ['服务','俊钦 :8001','定时扫描或 POST /api/junqin/scheduler/scan','请假审批时限、工单到期时间、冷却期','手动扫描限管理员，跳过已锁定或冷却中的记录。'],
    ['存储','MySQL · 俊钦','更新催办时间与升级级别','related_id、recipient、deadline','仅 Mock 幂等写入或更新 todo_item，真实模式不跨组直写。'],
    ['服务','俊钦 :8001 · 通知队列','remote_notify','接收人、业务编号、通知类型、跳转地址','真实模式在事务提交后投递，重试沿用原幂等键。'],
    ['服务','文浩 :8004 · [V1] M0-08','POST /api/wenhao/notify/send','user_id、channels、idempotency_key','按幂等键去重，区分入队回执和最终送达。'],
    ['编排','[V1] M3-10 待办提醒调度','POST /api/wenhao/reminders/run','mode、todo_type → dry_run、todo_type','独立调度按负责人汇总，preview 只统计，dispatch 才入队。']
  ]},
  {name: '学业进度与心理关怀隔离', steps: [
    ['接入端','官网 · 学生中心','/portal/#student','正式学生会话、可见模块','本人主动进入，只呈现获授权的学业入口。'],
    ['服务','齐镁 :8006 → 俊钦 :8001','POST /api/junqin/auth/verify-context','valid、authorized、demo_enabled、student_id','要求有效且授权，demo_enabled=false，拒绝演示上下文。'],
    ['服务','齐镁 :8006 · M4-05','GET /api/qimei/academic/deadlines','title、days_left、截止时间','按学生身份限定范围，展示本人及适用的公共截止事项。'],
    ['服务','齐镁 :8006 · M4-06','GET /api/qimei/progress','target_school、stage_label、stage_index、stage_total','仅返回本人的申请进度。'],
    ['接入端','官网 · 学业与申请视图','展示截止日与申请阶段','剩余天数、学校、阶段与进度','响应和页面均禁止向学生透传 psych_alert、风险评估和内部预警。']
  ]}
];
