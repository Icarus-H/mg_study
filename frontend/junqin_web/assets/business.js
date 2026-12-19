import { esc, action, icon, date, pad, stamp, tabs, form, field, input, area, options,
  info, empty, safeLink, badge, leaveTypes } from './ui.js'

export const endpoints = { leave: '/leave/requests', feedback: '/feedback/tickets', scores: '/scores' }
export const titles = { leave: '请假记录', feedback: '投诉工单', scores: '课程成绩' }
const ticketTypes = { complaint: '投诉', suggestion: '建议', consult: '咨询' }
const filters = {
  leave: { all: '全部', pending: '待审批', approved: '已通过', rejected: '已驳回', cancelled: '已撤销', returned: '已销假' },
  feedback: { all: '全部', pending: '待受理', processing: '处理中', resolved: '已解决', closed: '已结案' },
}

const range = row => {
  const a = date(row.start_time), b = date(row.end_time)
  return `${a} 至 ${a.slice(0,10) === b.slice(0,10) ? b.slice(11) : b}`
}
const source = code => ({ dify: 'Dify 摘要', local_rule: '本地智能摘要' })[code] || '内容摘要'
const resources = { leave: 'leave', feedback: 'feedback', scores: 'score' }
export function businessViews(user) {
  const can = permission => user.capabilities.includes(permission)
  const staff = user.visible_modules.includes('manage')
  const names = staff ? {
    leave: can('leave.approve') ? '请假审批' : '请假记录',
    feedback: can('feedback.follow') || can('feedback.escalated_follow') ? '投诉跟进' : '投诉工单',
    scores: can('score.create') || can('score.edit') ? '成绩管理' : '课程成绩',
  } : { leave: '请假中心', feedback: '售后投诉', scores: '我的成绩' }
  return Object.fromEntries(Object.entries(names).filter(([kind]) =>
    (staff || user.visible_modules.includes(kind)) && can(resources[kind] + '.view')))
}
const addButton = (kind, user) => {
  if (!user.capabilities.includes(resources[kind] + '.create')) return ''
  const label = { scores:'录入成绩', leave:'申请请假', feedback:'提交投诉' }[kind]
  return action('create', icon('add') + label)
}
const status = (kind, row) => badge(row.status, filters[kind]?.[row.status])
const studentName = (row, role) => role === 'student' ? '' : (row.student_name || '学生') + ' · '

function controls(kind, row, user, compact = false) {
  const link = (name, label, style = 'soft') =>
    action(name, label, style, `data-id="${Number(row.id)}"`)
  const can = permission => user.capabilities.includes(permission)
  const buttons = []
  const pending = row.status === 'pending'
  if (kind === 'leave') {
    if (pending && can('leave.approve')) buttons.push(link('approve', '审批', 'primary'))
    if (pending && can('leave.cancel')) buttons.push(link('cancel', '撤销申请', 'outline'))
    if (row.status === 'approved' && can('leave.return')) buttons.push(link('return', '销假'))
  }
  if (kind === 'feedback') {
    if (can('feedback.follow') || (can('feedback.escalated_follow') && row.escalated_level >= 2)) {
      if (pending) buttons.push(link('processing', '接单'))
      if (row.status === 'processing') buttons.push(link('resolved', '回填方案'))
      if (row.status === 'resolved') buttons.push(link('closed', '结案'))
    }
    if ((pending || row.status === 'processing') && can('feedback.supplement')) buttons.push(link('supplement', '补充材料'))
    if (['resolved','closed'].includes(row.status) && !row.satisfaction && can('feedback.rate')) buttons.push(link('rate', '评价'))
  }
  if (kind === 'scores' && can('score.edit')) buttons.push(link('edit', '修改成绩'))
  return compact ? buttons[0] || link('detail', '查看详情', 'outline') : buttons.join('')
}

const guides = {
  leave: ['请假指南', [
    ['提交申请','选择请假类型，填写开始时间、结束时间和事由。有证明材料时，可附上可访问的链接。'],
    ['等待审批','班主任审批前可以撤销。审批后，打开站内通知或请假记录查看老师的意见。'],
    ['返校销假','返校后，在已通过的申请旁点击「销假」，核对请假时间并确认返校。'],
  ]],
  feedback: ['投诉指南', [
    ['提交问题','描述发生时间、具体情况和希望获得的帮助。提交前可以预览摘要和分类。'],
    ['补充材料','工单在待受理或处理中时，可以补充说明和附件链接。'],
    ['评价处理结果','在已解决或已结案的工单中查看方案，为本次服务评价一次。'],
  ]],
}
export function guide(kind) {
  const [title, steps] = guides[kind]
  return [title, `<ol class="steps">${steps.map(([heading,body]) =>
    `<li><h3>${heading}</h3><p>${body}</p></li>`).join('')}</ol>`]
}

const priority = { pending: 0, processing: 1, approved: 1, resolved: 2 }
const countBy = (rows, status) => rows.filter(row => row.status === status).length
const recentFirst = (a,b) => (b.create_time || '').localeCompare(a.create_time || '') || b.id - a.id
const urgentFirst = (a,b) => (priority[a.status] ?? 3) - (priority[b.status] ?? 3) || recentFirst(a,b)

function hero({ user, kind, rows }) {
  const [title, description] = {
    leave: ['请假中心', '提交请假申请，跟踪审批进度，返校后及时销假。'],
    feedback: ['售后投诉中心', '提交问题、补充材料，随时查看老师的回复。'],
    scores: ['我的成绩', '查看各学期的课程成绩和老师备注。'],
  }[kind]
  const pending = countBy(rows, 'pending'), approved = countBy(rows,'approved')
  const status = [pending && `${pending} 条申请待审批`, approved && `${approved} 条申请已通过`].filter(Boolean)
  const message = kind === 'leave' && status.length
    ? `<span class="full-summary">${esc(user.real_name)}，你有 ${status.join('，')}。</span>
      <span class="short-summary">待审批 ${pending} 条<br>已通过 ${approved} 条</span>` : description
  return `<section class="hero"><div>
    <h1>${title}</h1><p>${message}</p>
    ${guides[kind] ? `<div class="hero-actions">${addButton(kind,user)}
      ${action('guide', icon('book',17) + guides[kind][0], 'outline')}</div>` : ''}
  </div></section>`
}

function support({ kind, user, rows }) {
  const count = countBy(rows,'pending')
  const text = {
    leave: `共 ${rows.length} 条请假记录，${count} 条待审批`,
    feedback: `共 ${rows.length} 张工单，${count} 张待受理，${countBy(rows,'processing')} 张处理中`,
    scores: `共 ${new Set(rows.map(r => r.student_id)).size} 名学生，${rows.length} 条课程成绩`,
  }[kind]
  return `<section class="staff-head"><div><h1>学生业务综管</h1>
      <p>${text}</p></div><div class="staff-actions">
      ${action('mailbox',icon('records',17)+'我的待办','outline','data-value="todos"')}
      ${addButton(kind,user)}</div></section>`
}

function duration(row) {
  const mins = Math.round((Date.parse(row.end_time) - Date.parse(row.start_time))/60000)
  if (!Number.isFinite(mins) || mins <= 0) return ''
  const days = Math.floor(mins/1440), hours = Math.floor(mins%1440/60), rest = mins%60
  return [days && days+' 天', hours && hours+' 小时', rest && rest+' 分钟'].filter(Boolean).join(' ')
}

function record(kind, row, user, compact) {
  const isScore = kind === 'scores', isLeave = kind === 'leave'
  const glyph = isLeave ? row.leave_type : kind
  const type = isLeave ? leaveTypes[row.leave_type] || '请假' : isScore ? row.course_name : row.title || row.category
  const headline = isLeave && !compact && row.reason ? row.reason : type
  const summary = isScore ? row.remark : isLeave ? (compact ? row.reason : '') : row.content
  const meta = isLeave ? range(row) : isScore ? row.semester
    : `${row.category || '其他'} · ${date(row.create_time)}`
  const span = isLeave && !compact && duration(row)
  const time = isLeave && !compact
    ? `<span class="type-label">${esc(type)}</span>${icon('time',15)}<span>${esc(meta)}</span>
       ${span ? `<span class="duration">${span}</span>` : ''}`
    : esc(meta)
  const secondary = summary && summary !== headline ? `<span class="truncate">${esc(summary)}</span>` : ''
  const identifier = Number(row.id)
  const end = controls(kind,row,user,compact)
  const tag = isScore ? `<b class="mark">${esc(row.score ?? '—')} 分</b>` : status(kind,row)
  const detailButton = compact ? '' : action('detail',icon('arrow',17),'quiet',
    `aria-label="查看详情 #${identifier}" data-id="${identifier}"`)
  return `<li class="record">
    <button type="button" class="record-body" data-action="detail" data-id="${identifier}">
      <span class="glyph ${esc(glyph)}">${icon(glyph,23)}</span>
      <span class="record-text"><span class="subject">
        <strong>${esc(studentName(row,user.role_code) + headline)}</strong>${tag}
      </span><span class="metadata">${time}</span>${secondary}</span>
    </button>
    <div class="tools">${end}${detailButton}</div></li>`
}

const covers = (row, day) => row.start_time?.slice(0,10) <= day && day <= row.end_time?.slice(0,10)
function calendar({ month, rows, day }) {
  const year = month.getFullYear(), m = month.getMonth(), today = stamp(new Date())
  const count = new Date(year, m+1, 0).getDate()
  const offset = (new Date(year, m, 1).getDay() + 6) % 7
  const days = Array.from({ length: Math.ceil((offset + count) / 7) * 7 }, (_, i) => {
    const d = new Date(year, m, i - offset + 1)
    const value = stamp(d)
    const marks = ['pending','approved'].filter(s => rows.some(r => r.status === s && covers(r,value)))
    const cls = [day === value ? 'picked' : '', value === today ? 'today' : '', d.getMonth() !== m ? 'muted' : '']
    const label = [value, ...marks.map(key => filters.leave[key])].join(' ')
    return action('day', d.getDate() + `<span>${marks.map(s => `<i class="${s}"></i>`).join('')}</span>`,
      cls.join(' '), `data-value="${value}" aria-pressed="${day === value}" aria-label="${label}"
      ${value === today ? 'aria-current="date"' : ''}`)
  })
  return `<section class="panel calendar">
    <header><h2>${icon('month',20)}请假日历</h2>${action('today', '今天', 'text')}</header>
    <div class="cal-month">${action('prev',icon('back',16),'quiet','aria-label="上月"')}
      <b>${year} 年 ${pad(m+1)} 月</b>
      ${action('next',icon('arrow',16),'quiet','aria-label="下月"')}</div>
    <div class="days">${[...'一二三四五六日'].map(v => `<span>${v}</span>`).join('')}${days.join('')}</div>
    <div class="legend"><i class="pending"></i>待审批<i class="approved"></i>已通过</div>
  </section>`
}

function progress(rows) {
  const steps = Object.entries(filters.feedback).slice(1)
  return `<section class="panel guide"><h2>${icon('report',20)}工单进度</h2>${steps.map(([k,label]) =>
    `<div>${badge(k,label)}<b>${countBy(rows,k)}</b></div>`).join('')}
    <p>问题解决后可以查看处理方案，并为本次服务评分。</p></section>`
}

const searchFields = {
  leave: row => [row.reason,leaveTypes[row.leave_type],row.start_time,row.end_time],
  feedback: row => [row.content,row.title,row.detail,row.category,row.solution],
  scores: row => [row.course_name,row.semester,row.remark],
}
function listTools({kind,role,query,sort}) {
  const hint = {leave:'事由或类型', feedback:'标题或内容', scores:'课程或学期'}[kind]
  const staffHint = { leave:'事由',feedback:'工单',scores:'课程' }[kind]
  const placeholder = role === 'student' ? `搜索${hint}…` : `搜索学生或${staffHint}…`
  const byTime = sort === 'time'
  const name = byTime ? '按提交时间排序' : '待处理优先'
  return `<div class="list-tools"><label class="search">${icon('search',17)}
    <input name="search" autocomplete="off" type="search" aria-label="搜索记录" maxlength="90"
      value="${esc(query)}" placeholder="${placeholder}"></label>
    ${kind !== 'scores' ? action('sort', icon('sort',17),byTime ? 'quiet sorted' : 'quiet',
      `title="${name}，点击切换" aria-label="按提交时间排序" aria-pressed="${byTime}"`) : ''}
    ${action('reload',icon('sync',17),'quiet','aria-label="刷新" title="刷新"')}</div>`
}

export function results(s) {
  const { kind, user, filter, rows, compact, day } = s
  const search = s.query.trim().toLowerCase()
  const list = rows.filter(row => (filter === 'all' || row.status === filter)
    && (kind !== 'leave' || !day || covers(row,day))
    && (!search || [row.student_name, '#' + row.id, ...searchFields[kind](row)].join(' ').toLowerCase().includes(search)))
  if (!compact) list.sort(s.sort === 'time' || kind === 'scores' ? recentFirst : urgentFirst)
  const filtered = day || search || filter !== 'all'
  const reset = filtered && !list.length ? action('clear-filters','清除筛选','outline') : ''
  const context = []
  if (day) context.push(action('clear-day',esc(day)+icon('close',13),'soft'))
  if (s.sort === 'time' && kind !== 'scores') context.push(action('sort','按提交时间排序'+icon('close',13),'soft'))
  const items = list.length ? `<ul>${list.map(row => record(kind,row,user,compact)).join('')}</ul>`
    : `<div class="no-results">${empty(filtered ? '没有符合条件的记录' : '暂无'+titles[kind],kind)}${reset}</div>`
  return {
    count: list.length,
    body: (context.length ? `<div class="selected-filters">${context.join('')}</div>` : '') + items,
  }
}

export function business(s) {
  const { kind,role,filter,compact } = s
  const owner = role === 'student'
  const sidebar = owner && !compact && kind !== 'scores'
  const add = addButton(kind,s.user)
  const { count,body } = results(s)
  const head = compact ? '' : owner ? hero(s) : support(s)
  const controls = compact ? (add || action('reload',icon('sync',16)+' 刷新','quiet')) : listTools(s)
  const tab = filters[kind] ? tabs(filters[kind],filter,'filter') : ''
  return `${head}
    ${!owner && Object.keys(s.views).length > 1 ? tabs(s.views,kind,'kind') : ''}
    <div class="${sidebar ? 'columns' : ''}">
      <section class="panel list">
        <header><h2>${compact ? '' : icon('records',20)}${titles[kind]}<small id="total" aria-live="polite">${count}</small></h2>
          ${controls}</header>
        ${s.attachment ? `<p id="pending-attachment" class="summary">已选择材料。${kind === 'leave'
          ? '点击「申请请假」带入证明链接。' : '点击「补充材料」或「提交投诉」带入附件链接。'}</p>` : ''}
        ${tab}
        <div id="results">${body}</div>
      </section>
      ${sidebar ? (kind === 'leave' ? calendar(s) : progress(s.rows)) : ''}
    </div>`
}

export function summaryCard(summary, category, origin) {
  return `<aside class="summary"><strong>${esc(category || '其他')}</strong><small>${source(origin)}</small>
    <p>${esc(summary)}</p></aside>`
}

export function detail(kind, row, user) {
  const common = [['学生', row.student_name], ['提交时间', row.create_time && date(row.create_time)]]
  let detailHtml = ''
  if (kind === 'leave') {
    detailHtml = info([...common, ['类型', leaveTypes[row.leave_type]], ['请假时间',range(row)],
      ['申请事由',row.reason], ['审批意见',row.approval_comment],
      ['审批时间',row.approval_time && date(row.approval_time)], ['撤销原因',row.cancel_reason],
      ['销假时间',row.return_time && date(row.return_time)]])
    if (row.attachment_url) detailHtml += safeLink(row.attachment_url)
  } else if (kind === 'feedback') {
    detailHtml = summaryCard(row.content,row.category,row.summary_source)
      + info([...common, ['类型',ticketTypes[row.ticket_type]], ['标题',row.title], ['原文与补充',row.detail],
        ['处理期限',row.due_time && date(row.due_time)], ['催办', ['','已提醒','已升级主管'][row.escalated_level]],
        ['解决方案',row.solution], ['解决时间',row.resolved_time && date(row.resolved_time)],
        ['满意度',row.satisfaction && `${row.satisfaction} / 5 星`]])
    detailHtml += (row.attachment_urls || []).map(safeLink).join('<br>')
  } else {
    detailHtml = info([...common, ['学期',row.semester], ['课程',row.course_name], ['成绩',row.score], ['备注',row.remark]])
  }
  return [`${titles[kind]} #${Number(row.id)}`, `${kind !== 'scores' ? status(kind,row) : ''}
    ${detailHtml}<footer>${controls(kind,row,user)}</footer>`]
}

const attachmentField = (value, label = '附件链接（选填）') => field(label,
  input('attachment_url',`type="url" maxlength="512" placeholder="https://" value="${esc(value)}"`))

export function creation(kind, students, attachment) {
  if (kind === 'leave') return ['申请请假', form('create',
    field('请假类型', `<select name="leave_type">${options(leaveTypes)}</select>`)
    + `<div class="pair">${field('开始时间',input('start_time','type="datetime-local" required'))}
      ${field('结束时间',input('end_time','type="datetime-local" required'))}</div>`
    + field('申请事由',area('reason','请说明请假事由','maxlength="1000" required'))
    + attachmentField(attachment,'证明链接（选填）'), '预览申请')]
  if (kind === 'feedback') return ['提交投诉', form('create',
    field('工单类型',`<select name="ticket_type">${options(ticketTypes)}</select>`)
    + field('标题（选填）',input('title','maxlength="120" placeholder="简述需要解决的问题"'))
    + field('问题描述',area('content','请描述发生时间、具体情况和希望得到的帮助','maxlength="3000" required'))
    + (attachment ? attachmentField(attachment) : '')
    + action('summary',icon('chat',16)+' 预览摘要与分类','text') + '<div id="summary"></div>', '预览工单')]
  if (!students.length) return ['录入成绩',empty('没有可录入成绩的学生')]
  const choices = Object.fromEntries(students.map(s => [s.id, `${s.real_name} · ${s.student_no || s.id}`]))
  return ['录入成绩', form('create',
    field('学生', `<select name="student_id">${options(choices)}</select>`)
    + field('课程',input('course_name','required maxlength="128"'))
    + field('学期',input('semester','required maxlength="32" placeholder="如 2026-2027-1"'))
    + scoreInput + field('备注（选填）',input('remark','maxlength="255"')), '预览成绩')]
}

const scoreInput = field('成绩',input('score','type="number" required min="0" max="100" step="0.01" placeholder="0 至 100"'))
const messages = {
  cancel: ['撤销申请', '确认撤销', field('撤销原因（选填）',input('cancel_reason','maxlength="255"'))],
  return: ['确认已返校并销假？', '确认销假'],
  approve: ['请假审批', '预览审批',
    field('审批决定',`<select name="status">${options({ approved:'通过', rejected:'驳回' })}</select>`)
      + field('审批意见',area('approval_comment','驳回时必填','maxlength="512"'))],
  processing: ['确认接手这张工单？', '确认接单'],
  resolved: ['回填解决方案', '预览解决方案',field('解决方案',area('solution','请写明处理结果与后续安排','required maxlength="2000"'))],
  closed: ['确认结束这张工单？', '确认结案'],
  supplement: ['补充材料','提交补充', field('补充说明',area('content','补充说明与附件至少填写一项','maxlength="1500"'))],
  rate: ['满意度评价', '提交评价', `<fieldset><legend>对本次处理满意吗？</legend><div class="stars">
    ${[1,2,3,4,5].map(n=>`<label><input type="radio" name="satisfaction" value="${n}" required><span>★</span>${n} 星</label>`).join('')}
    </div></fieldset>`],
  edit: ['修改成绩', '预览修改',scoreInput + field('修改原因',input('remark','required maxlength="255"'))],
}
export const edits = Object.keys(messages)
export function change(name, row, kind, attachment) {
  const [title, submit, inputs = ''] = messages[name]
  const brief = kind === 'leave' ? [['请假时间',range(row)],['申请事由',row.reason]]
    : kind === 'scores' ? [['课程',row.course_name],['原成绩',row.score]]
    : [['工单',row.title],['问题',row.detail || row.content],['解决方案',row.solution]]
  const extra = name === 'supplement' ? attachmentField(attachment) : ''
  return [title, form(name,info([['学生',row.student_name],...brief]) + inputs + extra, submit,row.id)]
}

export function reviewConfirm(row, data, kind) {
  if (kind === 'leave') return ['确认请假审批',form('confirm', info([
    ['学生',row.student_name],['请假时间',range(row)],['事由',row.reason],
    ['审批决定',data.status === 'approved' ? '通过' : '驳回'],['审批意见',data.approval_comment],
  ]),'确认审批',row.id)]
  return ['确认修改成绩',form('confirm', info([['学生', row.student_name],['课程',row.course_name],
    ['成绩变更', `${row.score} → ${data.score}`],['修改原因',data.remark]])
    + '<p class="hint">确认后将记录本次改分及其审计信息。</p>','确认修改',row.id)]
}

export function mutation(name, body, row, kind) {
  const endpoint = endpoints[kind]
  if (kind === 'feedback' && body.attachment_url) {
    const { attachment_url, ...rest } = body
    body = { ...rest, attachment_urls:[attachment_url] }
  }
  if (name === 'create') {
    if (kind === 'leave' && body.start_time >= body.end_time) throw new Error('结束时间应晚于开始时间。')
    return [endpoint,body]
  }
  const path = `${endpoint}/${row.id}`
  const payload = { ...body, version: row.version }
  if (kind === 'scores') return name === 'edit' ? [path + '/preview', payload] : [path, payload, 'PUT']
  if (['processing','resolved','closed'].includes(name)) return [path, { ...payload, status: name }, 'PATCH']
  if (name === 'approve' && !body.approval_comment && body.status === 'rejected') throw new Error('驳回时请填写审批意见。')
  if (name === 'approve') return [path + '/preview',payload]
  if (name === 'confirm') return [path + '/approve',payload]
  if (name === 'supplement' && !body.content && !body.attachment_urls) throw new Error('请补充说明或添加附件链接。')
  return [`${path}/${name}`,payload]
}
