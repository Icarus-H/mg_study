import {safeText} from './storage.js'

export const scopes = {progress:'申请进度', documents:'文书', tasks:'任务', materials:'材料', applications:'申请院校',
  communications:'沟通纪要', offers:'录取结果', predeparture:'行前准备', fees:'费用'}
export const stages = {planning:'规划定位', background:'背景提升', application_prep:'申请准备', application_followup:'申请跟进',
  pre_departure:'入学准备', overseas_growth:'海外成长'}
export const docTypes = {personal_statement:'个人陈述', resume:'简历', recommendation:'推荐信', translation:'翻译件', other:'其他'}
const words = {
  leave_approval:'请假审批', report_remind:'报告提醒', complaint_follow:'投诉跟进', confirmation:'信息确认', custom:'待办事项',
  reception:'接待待办', not_submitted:'未提交', replace:'替换', insert:'新增', delete:'移除', revoked_access:'已撤销',
  application:'申请', follow_up:'跟进', communication:'沟通', deadline:'节点', profile:'档案', exam:'考试', visa:'签证',
  paper:'论文', medical:'就医', transport:'交通', daily_life:'日常生活', transcript:'成绩单', language_score:'语言成绩',
  certificate:'证书', cv:'简历', ps:'个人陈述', planning_service:'规划服务', translation_service:'翻译服务',
  read:'只读', read_confirm:'可会签', review:'复核', update:'更新', create:'新建', accept:'接受', confirm:'确认',
  director:'总监', unassigned:'尚未分配', consultation:'咨询', pending_verification:'待核实', pending_review:'待审核',
  general:'通用', payment:'支付', background_improvement:'背景提升', application_service:'申请服务', overseas:'海外服务',
  fee:'费用', offer_change:'录取改选', registered:'已登记', profile_update:'档案更新', task_assigned:'任务分配',
  ...scopes, ...stages, ...docTypes,
  pending:'待处理', todo:'待办', done:'已完成', in_progress:'进行中', completed:'已完成', cancelled:'已取消',
  pending_student:'待学生确认', pending_guardian:'待监护人会签', confirmed:'已确认', issue:'需核对', verified:'已核验',
  draft:'草稿', ai_draft:'AI 草稿', published:'已发布', submitted:'已提交', processing:'处理中', approved:'已通过',
  delivered:'待验收', accepted:'已接受', declined:'已拒绝', rejected:'已退回', expired:'已到期', revoked:'已撤销',
  unconfigured:'待配置', superseded:'已被替换', disabled:'已停用', active:'生效中', authorized:'已授权',
  normal:'常规', paused:'暂停', weekly:'每周', once:'一次', daily:'每天', weekdays:'工作日', urgent:'紧急', high:'高', low:'低',
  sent:'已发送', sending:'发送中', missed:'已错过', reminded:'已提醒', open:'开放', closed:'已关闭', notified:'已告知',
  disputed:'有异议', agree:'同意', ack:'已知悉', dispute:'有异议', unpaid:'未支付', partial:'部分支付', paid:'已支付', refunded:'已退款',
  pending_consent:'等待同意', pending_push:'等待推送', waiting_api:'等待泽南 CRM 接入（waiting_api）', pushed:'已推送',
  push_failed:'推送失败', push_unknown:'推送结果待核实', opted_out:'已退出', invited:'已邀请',
  document_prep:'文书准备', under_review:'审核中', offer_received:'已获录取', visa_processing:'签证办理', enrolled:'已入学',
  service:'服务', document:'文书', material:'材料', third_party:'第三方', extra:'额外收费', leave:'请假', personal:'事假',
  sick:'病假', emergency:'紧急', returned:'已销假', consultant:'顾问', student:'学生', guardian:'监护人', staff:'工作人员',
  ai_checked:'AI 已核对', passed:'已通过', wechat:'微信', email:'邮件', phone:'电话', meeting:'面谈', public:'公开',
  resolved:'已解决', following:'跟进中', dismissed:'已排除', unknown:'待核实', unconfirmed:'待确认', ok:'正常',
  offer:'录取', conditional:'有条件录取', waitlist:'候补', reject:'未录取', interview:'面试', available:'可用',
  master:'硕士', bachelor:'本科', phd:'博士', online:'在线', offline:'离线', feedback:'反馈',
  teacher:'班主任', manager:'主管', greeting:'问候语', encouragement:'鼓励语', video:'视频', meme:'表情',
  withdrawn:'已撤回', main_consultant:'主顾问', writer:'文书顾问', application_consultant:'申请顾问', ai_assistant:'智能助手'
}
// 按可公开展示的字段取值，嵌套对象沿用相同规则。
const labels = {
  confirmer_role:'确认人身份', student_confirmed:'学生已确认', guardian_confirmed:'监护人已确认',
  student_comment:'学生意见', guardian_comment:'监护人意见', sender_notice:'发送提示',
  preferred_country:'意向地区', matched_policy_title:'匹配政策', consultant_name:'负责顾问', acknowledged:'已读',
  project_name:'项目', price:'参考价格', duration:'周期', match_reason:'匹配依据', pending_checks:'待核实', checked:'已核实',
  comparison:'版本对比', changes:'修改内容', before:'修改前', after:'修改后', previous_version:'上一版本', attachment_changed:'附件变更',
  academic_base:'学术基础', practice:'实践成果', major_fit:'专业匹配', highlights:'亮点', overall:'综合意见',
  language_issues:'表达问题', logic_issues:'逻辑问题', fact_conflicts:'事实核对', template_risk:'模板化检查',
  email_address_masked:'申请邮箱', sender_masked:'发件人', email_account_masked:'邮箱', due_time:'截止时间', event_title:'事件',
  contract_count:'合同数', contract_final_total:'合同总额', charge_total:'费用合计', unpaid_contracts:'未付清合同',
  IELTS:'雅思', TOEFL:'托福', ielts:'雅思', toefl:'托福', GRE:'GRE', gmat:'GMAT', PTE:'PTE',
  title:'标题', name:'名称', student_name:'学生', student_no:'学号', user_name:'成员', team_role:'分工', department:'部门',
  status:'状态', state:'当前状态', version_no:'版本', revision:'修订版', is_current:'当前版本', change_note:'修改说明',
  description:'说明', content:'内容', summary:'摘要', notice:'提示', note:'备注', notes:'备注', reason:'原因', detail:'详情',
  school:'学校', country:'国家或地区', target_school:'申请院校', target_major:'目标专业', target_country:'意向地区',
  degree:'学位', intake:'入学季', stage:'阶段', stage_explanation:'阶段依据', progress_detail:'进展', next_action:'下一步',
  handler_name:'负责人', handler:'经办人', portal_url:'申请链接', application_no:'申请编号', deadline:'截止时间',
  gpa:'平均绩点', academic_background:'教育背景', experiences:'个人经历', career_goal:'职业目标', language_scores:'语言成绩',
  strengths:'优势', weaknesses:'待提升', suggestions:'建议', recommendations:'建议', improvement_plan:'提升计划',
  action_plan:'行动计划', evidence:'佐证', source_notes:'补充说明', confirmed_by_student:'本人已确认',
  task_type:'任务类型', priority:'优先级', owner_name:'负责人', due_at:'截止时间', result:'结果', material_type:'材料类型',
  submit_deadline:'提交期限', verify_status:'核验结果', verify_note:'核验意见', file_url:'文件链接', submit_status:'提交状态',
  email_address:'申请邮箱', authorization_status:'授权范围状态', authorization_scope:'授权范围', subject:'邮件主题', sender:'发件人',
  received_at:'收到时间', action_required:'需要处理', body_excerpt:'邮件节选', occurred_at:'沟通时间', channel:'沟通方式',
  ai_summary:'纪要', decisions:'决定', todos:'待办', participants:'参与人', changed:'变更', next_step:'下一步', time:'时间',
  create_time:'记录时间', update_time:'更新时间', confirmed_at:'确认时间', completed_at:'完成时间', expires_at:'到期时间',
  guardian_name:'监护人', relation:'关系', authorized_at:'授权时间', visible_scopes:'可见范围', can_confirm_documents:'允许文书会签',
  doc_type:'文书类型', outline:'提纲', core_theme:'核心主题', target_abilities:'目标能力', avoid_duplication:'避免重复',
  basis:'分析依据', uncertainty:'待确认', is_fallback:'使用降级结果', authenticity_confirmed:'已确认真实性',
  declaration_text:'真实性声明', target_type:'核验对象', consistency_status:'一致性', source_evidence:'依据', issues:'待核实项',
  issue_detail:'核对说明', comment:'意见', confirmations:'确认记录', reviewer:'审核人', review:'审核意见', role:'身份',
  acceptance_criteria:'验收标准', evidence_url:'凭据链接', reject_reason:'退回原因', delivered_at:'交付时间',
  program:'项目', scholarship:'奖学金', deposit_amount:'押金', deposit_deadline:'押金截止日', acceptance_deadline:'接受截止日',
  offer_url:'录取链接', result_type:'录取结果', category:'分类', provider:'提供方', original:'原决定', requested:'申请改为',
  responsibility_note:'责任说明', estimated_cost:'预计费用', document_url:'资料链接', cost_note:'费用说明', url:'详情链接',
  deadline_type:'节点类型', reminder_enabled:'开启提醒', reminder_days:'提前天数', days_left:'剩余天数', exam_name:'考试',
  exam_date:'考试日期', exam_location:'考点', exam_type:'考试类型', remind_at:'提醒时间（北京时间）', repeat_rule:'重复', timezone:'时区',
  local_time:'当地时间', course_name:'课程', score:'分数', credit:'学分', semester:'学期', publication:'发布状态', service_type:'服务类型',
  leave_type:'请假类型', start_time:'开始时间', end_time:'结束时间', approval_comment:'审批意见', synced_at:'同步时间',
  mode:'关怀频率', quiet_start:'免打扰开始时', quiet_end:'免打扰结束时', use_scores:'允许参考成绩', skip_date:'跳过日期',
  last_interaction_time:'上次互动', self_report:'自述', record_date:'日期', resources:'支持资源', desc:'说明', choices:'可选支持',
  number:'号码', phone:'电话', disclaimer:'说明', emergency_numbers:'紧急电话', video_url:'视频地址', target_audience:'适用人群',
  applicable_region:'适用地区', valid_until:'有效期', discount_policy:'权益规则', is_mine:'本人发送', last_content:'最近消息',
  unread_count:'未读数', enabled:'允许私信', anti_harassment:'防骚扰', show_online:'展示在线状态', reply_count:'回复数',
  service_name:'服务名称', unit_price:'单价', deliverables:'交付内容', quantity_limit:'数量上限', revision_limit:'修改次数',
  third_party_fee_note:'第三方费用', refund_policy:'退款政策', service_period:'服务期限', contract_no:'合同编号',
  total_amount:'总额', discount_amount:'减免', final_amount:'应付金额', currency:'币种', payment_status:'支付状态',
  contains:'包含', excludes:'不含', extra_charge_rules:'额外收费规则', refund_terms:'退款条款', decision:'确认结果',
  start_date:'开始日期', end_date:'结束日期', item_name:'收费项目', charge_type:'费用类型', amount:'金额',
  trigger_condition:'收费条件', notified_before_charge:'已事前告知', survey_type:'评价对象', contracts:'合同', charges:'费用',
  consent:'同意推荐', contact_preference:'联系偏好', policy:'说明', interest_type:'意向', intended_country:'意向地区',
  referral_code:'邀请码', rules:'规则', reward_status:'奖励状态', copy:'推荐说明', missing:'待补充', major:'专业',
  message:'处理结果', action:'操作', plan_summary:'方案摘要', question:'提问', answer:'回复'
}
export const managementLabels = {
  emotion_tag:'情绪类型', suggested_response:'回复建议', content_type:'内容类型', media_url:'媒体地址',
  counts:'统计', kpis:'指标', tasks_due:'到期任务', tasks_on_time:'按时任务', tasks_total:'全部任务', tasks_open:'待办任务',
  tasks_overdue:'逾期任务', documents_current:'当前文书', offers_total:'录取记录', materials_current:'当前材料',
  deliverables_total:'交付物', authenticity_checks:'真实性核查', task_on_time_rate:'任务准时率', material_issue_rate:'材料问题率',
  progress_update_timeliness:'进度更新及时性', avg_satisfaction:'平均满意度', delivery_completeness:'交付完整率',
  compliance_issue_rate:'合规问题率', complaint_response_minutes:'投诉响应时间（分钟）'
}

export function display(value) {
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') return ''
  if (Object.hasOwn(words, value)) return words[value]
  const text = safeText(value)
  if (/emotion_score|keywords|risk_level|psych_alert|来源[：:]\s*沟通记录\s*#/i.test(text)) return '隐私信息已隐藏'
  return text.replace(/\b[a-z]+(?:_[a-z]+)+\b/g, k => Object.hasOwn(words,k) ? words[k] : k)
}
export function el(tag, text = '', cls = '') {
  const item = document.createElement(tag)
  item.className = cls
  item.textContent = display(text)
  return item
}
export function button(title, run, cls = 'hub-action') {
  const b = el('button', title, cls)
  b.type = 'button'
  b.onclick = run
  return b
}
export function link(title, href) {
  const a = el('a', title)
  a.href = href
  return a
}
export function details(row, extra = {}, depth = 0) {
  const dl = el('dl', '', 'hub-fields')
  if (!row || depth > 5) return dl
  for (const [key, v] of Object.entries(row)) {
    const label = extra[key] || labels[key]
    if (typeof label !== 'string' || v == null || v === '' || (Array.isArray(v) && !v.length)) continue
    const dd = el('dd')
    for (const part of Array.isArray(v) ? v : [v]) {
      if (part == null) continue
      if (typeof part === 'object') {
        const sub = details(part, extra, depth+1)
        if (sub.childElementCount) dd.append(sub)
      } else if (key.endsWith('url') && /^https?:\/\//i.test(part)) {
        const a = link('打开' + label, part)
        a.target = '_blank'
        a.rel = 'noopener noreferrer'
        dd.append(a)
      } else if (typeof part === 'number' && ['task_on_time_rate','material_issue_rate','progress_update_timeliness','delivery_completeness','compliance_issue_rate'].includes(key)) {
        dd.append(el('div',part.toLocaleString('zh-CN',{style:'percent',maximumFractionDigits:2})))
      } else if (typeof part === 'string' && /^[\[{]/.test(part.trim())) {
        // 某些旧记录把结构化内容存成了字符串。
        try {
          const parsed = JSON.parse(part)
          for (const item of Array.isArray(parsed) ? parsed : [parsed]) {
            if (item && typeof item === 'object') dd.append(details(item,extra,depth+1))
            else dd.append(el('div',item))
          }
        } catch { dd.append(el('div',part)) }
      } else dd.append(el('div', row[key+'_label'] || part))
    }
    if (dd.childElementCount) dl.append(el('dt',label),dd)
  }
  return dl
}
export function heading(row, fallback) {
  return row.title || row.target_school || row.name || row.item_name || row.service_name || row.course_name ||
    row.exam_name || row.guardian_name || row.school || row.subject || row.email_address_masked || row.email_address || row.user_name ||
    row.core_theme || row.interest_type || row.question || row.student_name || row.service_type ||
    row.last_content || row.referral_code || row.summary || fallback
}
export function line(title, hint, show) {
  const b = button('', () => show(b), 'hub-line')
  b.append(el('strong', title), el('span', hint))
  return b
}
export function errorNote(parent, err, retry) {
  const note = el('div', '', 'hub-error')
  note.role = 'alert'
  const message = err.reason || ({
    401:'请重新登录。', 403:'当前账号或授权范围无法办理。', 404:'记录已不存在，请刷新。',
    409:'记录已变更，请刷新后核对。', 422:'请核对必填项和格式。', 400:'请核对填写内容及当前办理状态。'
  })[err.status] || '暂时无法确认结果，请重新读取记录。'
  note.append(el('p', message))
  if (retry) note.append(button('重新加载', retry))
  parent.append(note)
}
export function selector(title, choices, selected, change) {
  const label = el('label', title, 'hub-select')
  const select = el('select')
  choices.forEach(([key,name]) => select.add(new Option(display(name),key)))
  select.value = selected
  select.onchange = () => change(select.value)
  label.append(select)
  return label
}
export function action(label, path, fields = [], method = 'POST', fixed = {}) {
  return {label,path,fields,method,fixed}
}
export function scopeAction(row) {
  return {...action('调整授权范围','workspace/guardians/'+row.id+'/scope'),scope:true}
}
function scopePreview(row, data) {
  const summary = r => (r.visible_scopes || []).map(k => scopes[k]).join('、') || '不开放任何板块'
  return [data, {before:summary(row), after:summary(data),
    sign:display(row.can_confirm_documents === true) + ' → ' + display(data.can_confirm_documents === true)},
    {before:'变更前',after:'变更后',sign:'文书会签'}]
}
export function documentActions(row) {
  const path = 'progress/documents/'+row.id+'/confirm'
  return [action('确认文书',path,[],'POST',{action:'confirm'}),
    action('退回修改',path,[['comment','修改意见','memo',true]],'POST',{action:'reject'})]
}

// 字段约定为 [键名, 标签, 类型或选项, 是否必填, 默认值]。
function editor(form, spec, row) {
  const readers = []
  const names = {}
  function add([key, caption, type = 'text', required = false, initial = row[key]]) {
    names[key] = caption
    const label = el('label', caption + (required ? '（必填）' : ''))
    const choice = typeof type === 'object'
    const input = el(choice ? 'select' : type === 'memo' ? 'textarea' : 'input')
    if (choice) {
      for (const [k,v] of Object.entries(type)) input.add(new Option(v, k))
    } else if (type !== 'memo') {
      input.type = ['number','hour','money','rating'].includes(type) ? 'number' : type
      if (type === 'hour') { input.min = 0; input.max = 23 }
      if (type === 'rating') { input.min = 1; input.max = 5 }
      if (type === 'money') { input.min = 0; input.step = '0.01' }
      if (type === 'days') input.pattern = '[0-9]+(,[0-9]+)*'
    }
    input.name = key
    input.required = required
    if (required && ['text','memo'].includes(type)) input.oninput = () => input.setCustomValidity(input.value.trim() ? '' : '请填写有效内容')
    if (type === 'checkbox') {
      label.className = 'hub-check'
      input.checked = !!initial
      label.prepend(input)
    } else {
      if (initial != null && (!choice || Object.hasOwn(type,initial))) {
        input.value = type === 'datetime-local' ? String(initial).replace(' ','T').slice(0,16) : initial
      }
      label.append(input)
    }
    form.append(label)
    readers.push((body, preview) => {
      let value = input.value.trim()
      if (type === 'checkbox') value = input.checked && !input.disabled
      else if (!value) return
      else if (input.type === 'number') value = Number(value)
      else if (type === 'days') value = value.split(',').map(Number)
      else if (type === 'list') value = value.split(/[，,]/).map(s => s.trim()).filter(Boolean)
      body[key] = value
      preview[key] = choice ? type[value] : value
    })
    return input
  }
  if (spec.revokeScope) return () => scopePreview(row, spec.fixed)
  if (spec.scope) {
    const boxes = Object.entries(scopes).map(([key, caption]) =>
      add([key, caption, 'checkbox', false, row.visible_scopes?.includes(key)]))
    const sign = add(['can_confirm_documents','允许监护人会签文书','checkbox'])
    const documents = form.elements.namedItem('documents')
    documents.onchange = () => {
      sign.disabled = !documents.checked
      if (sign.disabled) sign.checked = false
    }
    documents.onchange()
    return () => {
      const data = { visible_scopes: boxes.filter(b => b.checked).map(b => b.name), can_confirm_documents: sign.checked }
      return scopePreview(row, data)
    }
  }
  spec.fields.forEach(add)
  return () => {
    const body = {...spec.fixed}, preview = {}
    readers.forEach(read => read(body, preview))
    return [body, preview, names]
  }
}

function inspector(root, trigger, title, row, actions, ctx, refresh, more) {
  const dialog = el('dialog', '', 'hub-drawer')
  dialog.setAttribute('aria-modal', 'true')
  dialog.setAttribute('aria-label', title)
  const header = el('div', '', 'hub-head')
  const close = button('关闭', () => dialog.close())
  header.append(el('h2', title), close)
  const content = el('div')
  const controls = el('div', '', 'hub-tools')
  const task = el('div')
  dialog.append(header, content, controls, task)
  let changed = false
  function render(data, options) {
    content.replaceChildren(details(data, ctx.labels))
    controls.replaceChildren()
    for (const spec of options.filter(Boolean)) {
      controls.append(button(spec.label, () => start(spec, data)))
    }
  }
  function start(spec, data) {
    controls.hidden = true
    const form = el('form')
    form.append(el('h3', spec.label))
    const read = editor(form, spec, data)
    const next = el('button', '预览变更', 'hub-primary')
    const cancel = button('取消', () => {
      task.replaceChildren()
      controls.hidden = false
      if (!controls.childElementCount) dialog.close()
      else controls.firstChild.focus()
    })
    form.append(next, cancel)
    task.replaceChildren(form)
    form.onsubmit = event => {
      event.preventDefault()
      const [params, preview, labels] = read()
      const box = el('section', '', 'hub-preview')
      const back = button('返回修改', () => { box.remove(); form.hidden = false; next.focus() })
      const send = button('确认提交', async () => {
        send.disabled = back.disabled = true
        try {
          const [path, body] = spec.request ? spec.request(params) : [spec.path, params]
          const result = await ctx.request(path, {method:spec.method, body:spec.method === 'DELETE' ? undefined : body})
          if (!dialog.open) { if (root.isConnected) refresh(); return }
          changed = true
          const status = result?.lead?.status || result?.status || result?.push_result?.status
          const msg = status ? '处理结果 · ' + display(status) : '请求已完成'
          const receipt = el('div', msg, 'hub-receipt')
          receipt.role = 'status'
          task.replaceChildren(receipt)
          if (result?.is_fallback) task.append(el('p','本次使用了降级结果，请人工复核。'))
          if (typeof result?.message === 'string') task.append(el('p', result.message))
          if (result?.sender_notice) task.append(el('p', result.sender_notice))
          const saved = result && Object.values(result).find(v => v && typeof v === 'object' && !Array.isArray(v) && ('id' in v || 'status' in v))
          task.append(details(saved || result, ctx.labels), button('完成并刷新', () => dialog.close()))
          task.lastChild.focus()
        } catch (err) {
          if (!dialog.open) return
          back.disabled = false
          errorNote(box, err, () => { changed = true; dialog.close() })
        }
      }, 'hub-primary')
      box.append(el('h3','确认操作 · ' + spec.label))
      if (spec.allStudents) {
        box.append(el('p','此公共节点的变更将影响全体学生。'))
      } else if (ctx.studentName && !spec.global) {
        box.append(el('p','当前学生 · ' + ctx.studentName))
      }
      if (Object.keys(data).length) box.append(el('p', heading(data,title)))
      box.append(details(preview, labels), send, back)
      form.hidden = true
      task.append(box)
      back.focus()
    }
    if (!spec.fields.length && !spec.scope) form.requestSubmit()
    else form.querySelector('input,textarea,select')?.focus()
  }
  dialog.onclose = () => {
    dialog.remove()
    trigger.focus({preventScroll:true})
    if (changed && root.isConnected) refresh()
  }
  dialog.onclick = e => {
    const rect = dialog.getBoundingClientRect()
    if (e.target === dialog && (e.clientX < rect.left || e.clientY < rect.top || e.clientY > rect.bottom)) dialog.close()
  }
  root.append(dialog)
  render(row, actions)
  dialog.showModal()
  if (!Object.keys(row).length && actions.length === 1) start(actions[0], row)
  if (more) {
    async function load() {
      content.replaceChildren(el('p','正在读取…'))
      controls.replaceChildren()
      try {
        const [item, ops, children = []] = await more(row)
        if (!dialog.open) return
        render(item, ops)
        for (const [child, choices] of children) {
          content.append(details(child, ctx.labels))
          for (const op of choices) content.append(button(op.label, () => start(op,child)))
        }
      } catch (err) {
        content.replaceChildren()
        errorNote(content, err, load)
      }
    }
    load()
  }
}

export function hub(root, ctx) {
  root.classList.add('hub')
  function inspect(trigger, title, row, ops = [], more) {
    inspector(root, trigger, title, row, ops, ctx, ctx.refresh, more)
  }
  function section(title, path, options = {}) {
    const block = el('section', '', 'hub-block')
    const ops = actions => options.global ? actions.filter(Boolean).map(spec => ({...spec,global:true})) : actions
    const header = el('div', '', 'hub-head')
    header.append(el('h3', title))
    const list = el('div')
    block.append(header, list)
    root.append(block)
    let query = ''
    let requestId = 0
    if (options.query) {
      const filters = el('details','','hub-query')
      const form = el('form')
      filters.append(el('summary','填写条件，匹配项目'),form)
      for (const [key,caption] of options.query) {
        const field = el('label',caption)
        const input = el('input')
        input.name = key
        input.required = !caption.includes('可选')
        field.append(input)
        form.append(field)
      }
      form.append(el('button','查询项目','hub-primary'))
      form.onsubmit = event => {
        event.preventDefault()
        const params = new URLSearchParams()
        for (const [key,value] of new FormData(form)) if (value.trim()) params.set(key,value.trim())
        query = '?' + params
        load()
      }
      header.after(filters)
    }
    async function load() {
      const id = ++requestId
      list.replaceChildren(el('p', '正在读取…'))
      try {
        const data = typeof path === 'string' ? await ctx.request(path+query) : await path()
        if (id !== requestId || !block.isConnected) return
        list.replaceChildren()
        const rows = options.rows ? options.rows(data) : data.items ?? data
        const info = options.note?.(data)
        if (info) list.append(el('p', info))
        if (!rows.length && !info) list.append(el('p', options.empty || '暂无记录'))
        const rest = el('details')
        rest.append(el('summary', '展开其余 ' + (rows.length - 5) + ' 条'))
        rows.forEach((item, index) => {
          const row = typeof item === 'string' ? {name:item} : item
          const name = options.name?.(row) || heading(row, title)
          const hint = options.hint?.(row) || row.status_label || (typeof row.status === 'string' && row.status) || row.verify_status ||
            row.stage_label || row.stage || row.authorization_status || row.state || row.category_label || row.create_time || '查看'
          const b = line(name, hint, trigger => inspect(trigger, title, row,
            ops(options.actions?.(row) || []), options.more))
          ;(index < 5 ? list : rest).append(b)
        })
        if (rows.length > 5) list.append(rest)
      } catch (err) {
        if (id !== requestId || !block.isConnected) return
        list.replaceChildren()
        errorNote(list, err, load)
      }
    }
    for (const item of ops(options.add || [])) {
      header.append(button(item.label, e => inspect(e.currentTarget, item.label, {}, [item])))
    }
    load()
  }
  return { section, inspect }
}
