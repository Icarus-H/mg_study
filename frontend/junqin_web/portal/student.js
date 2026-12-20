import { api } from './api.js'
import { safeText } from './storage.js'
import { renderButler } from './butler.js'
import { renderLifecycle } from './lifecycle-hub.js'

const domains = [
  ['overview','总览'], ['butler','AI 留学管家'], ['applications','申请与文书','M4'], ['academic','学业与考务','M4'],
  ['fees','费用与授权','M4'], ['life','生活与成长','M4']
]
const pages = [
  ['overview', '总览'],
  ['leave', '请假办理', 'leave', 'leave.view'],
  ['feedback', '反馈与投诉', 'feedback', 'feedback.view'],
  ['scores', '我的成绩', 'scores', 'score.view'],
  ['academic', '学业截止日', 'M4'],
  ['progress', '申请进度', 'M4']
]
const paths = {
  leave: '/api/junqin/leave/requests', feedback: '/api/junqin/feedback/tickets',
  scores: '/api/junqin/scores',
  progress: '/api/qimei/progress', notifications: '/api/junqin/notifications', todos: '/api/junqin/todos'
}
const leaveTypes = { personal: '事假', sick: '病假', emergency: '紧急请假' }
const ticketTypes = { complaint: '投诉', suggestion: '建议', consult: '咨询' }
const leaveStates = {
  pending: '待审核', approved: '已批准', rejected: '已驳回', cancelled: '已撤销', returned: '已销假'
}
const ticketStates = { pending: '待受理', processing: '处理中', resolved: '已解决', closed: '已结案' }
const todoLabels = {
  report_remind: '报告提醒', leave_approval: '请假审批', complaint_follow: '投诉跟进',
  confirmation: '信息确认', psych_alert: '待办事项', custom: '待办事项', reception: '接待待办'
}

function todoTitle(title) {
  return String(title || '待办事项').replace(/[a-z]+(?:_[a-z]+)*/gi, key => {
    const type = key.toLowerCase()
    return Object.hasOwn(todoLabels, type) ? todoLabels[type] : key
  })
}

const date = value => value ? value.slice(0, 16).replace('T', ' ') : '—'
const address = key => '#student/' + key

function publicMessage(row) {
  return ![row.todo_type, row.notification_type, row.related_type].some(value =>
    ['psych_alert', 'student_psych_alert'].includes(String(value).trim().toLowerCase()))
}

export function studentPage(hash, navigation = domains, available = pages) {
  return [...navigation, ...available].find(([key]) => address(key) === hash) || pages[0]
}

export function renderStudent({ root, profile, token, signal, expire, node, button, back, conversation }) {
  const can = action => profile.capabilities.includes(action)
  const available = pages.filter(([, , module, permission]) =>
    (!module || profile.visible_modules.includes(module)) && (!permission || can(permission)))
  const hasHub = profile.visible_modules.includes('M4')
  const navigation = hasHub ? domains : available
  const [page, label] = studentPage(location.hash, navigation, available)
  if (page === 'butler') {
    return renderButler({ root, token, signal, back, expire, conversation, pages: available.map(([key]) => key) })
  }
  if (location.hash !== address(page)) history.replaceState(null, '', address(page))

  const center = node('section')
  center.id = 'student'
  const heading = node('h1', '正式学生中心')
  const nav = node('nav')
  nav.setAttribute('aria-label', '学生中心')
  const parent = { leave:'academic', scores:'academic', feedback:'life', progress:'applications' }
  const active = hasHub ? parent[page] || page : page
  for (const [key, title] of navigation) {
    const link = node('a', title)
    link.href = address(key)
    if (active === key) link.setAttribute('aria-current', 'page')
    nav.append(link)
  }
  const bar = node('div', null, 'ledger-heading')
  const title = node('h2', page === 'overview' ? '我的留学进度' : label)
  title.tabIndex = -1
  bar.append(title)
  const message = node('div', null, 'notice')
  message.setAttribute('role', 'status')
  const content = node('div')
  center.append(heading, nav)
  if (hasHub && page === 'overview') {
    const entry = node('a', null, 'butler-entry')
    entry.href = address('butler')
    entry.append(node('strong', 'AI 留学管家'), node('span', '请假、反馈、查成绩，聊天中就能办'), node('b', '开始对话 →'))
    center.append(entry)
  }
  center.append(bar, message, content)
  root.replaceChildren(center)
  title.focus({ preventScroll: true })

  // 每栏独立读取。学业服务鉴权或连接失败时，仍可使用本站业务。
  async function load(target, key, render, query = '') {
    const external = key === 'progress'
    target.setAttribute('aria-live', 'polite')
    target.replaceChildren(node('p', '正在读取…'))
    try {
      const requestSignal = external ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : signal
      const data = await api(paths[key] + query, { token, signal: requestSignal })
      if (signal.aborted || !target.isConnected) return
      const items = external ? data.items : data
      if (!Array.isArray(items)) throw new Error()
      target.replaceChildren()
      render(target, items)
    } catch (error) {
      if (signal.aborted || !target.isConnected) return
      if (!external && error.status === 401) return expire()
      const service = external ? '申请进度' : '记录'
      target.replaceChildren(node('p', service + '暂时无法读取，请稍后重试。'),
        button('重新加载', () => load(target, key, render, query), 'secondary'))
    }
  }

  function inbox(target, rows, todo) {
    const visible = rows.filter(publicMessage).filter(row =>
      !todo || ['pending', 'in_progress'].includes(row.status))
    if (!visible.length) target.append(node('p', todo ? '暂无待办事项。' : '暂未收到通知。'))
    const more = node('details')
    more.append(node('summary', '其余 ' + (visible.length - 3) + ' 条'))
    visible.forEach((item, i) => {
      const row = node('article', null, 'ledger-row')
      const line = node('div', null, 'row-title')
      line.append(node('strong', todo ? todoTitle(item.title) : item.title))
      if (todo && item.due_time) line.append(node('small', date(item.due_time) + ' 前'))
      if (!todo) line.append(node('small', date(item.create_time)))
      row.append(line)
      if (item.content) row.append(node('p', item.content))
      const group = i < 3 ? target : more
      group.append(row)
    })
    if (visible.length > 3) target.append(more)
  }

  function progress(target, rows) {
    if (!rows.length) target.append(node('p', '还没有申请记录。'))
    for (const { target_school, target_major, stage_label, stage_index, stage_total,
      progress_detail, deadline } of rows) {
      const item = node('article', null, 'stage')
      const line = node('div', null, 'row-title')
      line.append(node('h3', target_school), node('b', stage_label, 'stamp'))
      item.append(line)
      if (target_major) item.append(node('p', target_major))
      if (Number.isInteger(stage_index) && Number.isInteger(stage_total) &&
          stage_index >= 1 && stage_index <= stage_total) {
        const track = node('div', null, 'stage-track')
        const meter = node('progress')
        meter.max = stage_total
        meter.value = stage_index
        meter.setAttribute('aria-label', '申请阶段')
        track.append(meter, node('small', '阶段 ' + stage_index + ' / ' + stage_total))
        item.append(track)
      }
      if (page === 'progress' && progress_detail) item.append(node('p', progress_detail))
      if (deadline) item.append(node('small', '截止日期　' + date(deadline)))
      target.append(item)
    }
  }

  function overview() {
    const today = new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai', month: 'long', day: 'numeric', weekday: 'long'
    }).format(new Date())
    bar.append(node('time', today))
    content.className = 'daybook'
    const left = node('div')
    content.append(left)
    function column(parent, name, key, render) {
      const caption = node('h3', name)
      const list = node('div')
      parent.append(caption, list)
      load(list, key, render)
    }
    column(left, '我的待办', 'todos', (target, rows) => inbox(target, rows, true))
    column(left, '站内通知', 'notifications', inbox)
  }

  function ledger(target, headings, rows) {
    if (!rows.length) return target.append(node('p', '暂无成绩记录。'))
    const table = node('table')
    table.setAttribute('aria-label', label)
    const head = table.createTHead().insertRow()
    for (const name of headings) head.append(node('th', name))
    const body = table.createTBody()
    for (const values of rows) {
      const row = body.insertRow()
      values.forEach((value, index) => {
        const cell = row.insertCell()
        cell.dataset.label = headings[index]
        cell.append(node('span', value ?? '—'))
      })
    }
    target.append(table)
  }

  function scores(target, rows) {
    ledger(target, ['课程名称', '学期', '成绩', '学分', '备注'],
      rows.map(item => [item.course_name, item.semester, item.score, item.credit, item.remark || '—']))
  }

  const leave = page === 'leave'
  const filter = node('select')
  function refresh() {
    const list = node('div')
    content.replaceChildren(list)
    const query = leave && filter.value ? '?status=' + filter.value : ''
    load(list, page, records, query)
  }

  function records(target, items) {
    if (!items.length) target.append(node('p', leave ? '没有符合条件的请假记录。' : '暂无反馈记录。'))
    for (const item of items) {
      const row = node('article', null, 'record')
      const body = node('div')
      const state = (leave ? leaveStates : ticketStates)[item.status]
      const name = leave ? leaveTypes[item.leave_type] : item.title || ticketTypes[item.ticket_type]
      body.append(node('small', (leave ? '请假单' : '工单') + ' #' + item.id + '　' + date(item.create_time)),
        node('h3', name))
      if (leave) {
        body.append(node('strong', date(item.start_time) + ' 至 ' + date(item.end_time)),
          node('p', item.reason))
        if (item.approval_comment) body.append(node('p', '回复　' + item.approval_comment))
      } else {
        body.append(node('small', item.category), node('p', item.content))
        if (item.solution) body.append(node('p', '处理结果　' + item.solution))
        if (item.satisfaction != null) body.append(node('strong', '已评价　' + item.satisfaction + ' 分'))
      }
      const actions = node('div', null, 'record-actions')
      actions.append(node('b', state || '状态待核实', 'stamp'))
      function action(key, text) {
        if (!can(page + '.' + key)) return
        actions.append(button(text, () => editRecord(key, text, item), 'secondary'))
      }
      if (leave) {
        if (item.status === 'pending') action('cancel', '撤销请假')
        if (item.status === 'approved') action('return', '销假')
      } else {
        if (['pending', 'processing'].includes(item.status)) action('supplement', '补充材料')
        if (['resolved', 'closed'].includes(item.status) && item.satisfaction === null) action('rate', '评价')
      }
      row.append(body, actions)
      target.append(row)
    }
  }

  function options(select, labels) {
    for (const [value, text] of Object.entries(labels)) select.add(new Option(text, value))
  }

  function editRecord(action, name, item) {
    const dialog = node('dialog', null, 'student-form')
    dialog.setAttribute('aria-label', name)
    const form = node('form')
    form.autocomplete = 'off'
    const fields = node('fieldset')
    const review = node('div', null, 'review')
    const status = node('div', null, 'error')
    status.setAttribute('role', 'status')
    const buttons = node('div', null, 'actions')
    const close = button('取消', () => dialog.close(), 'secondary')
    const change = button('返回修改', reset, 'secondary')
    const submit = node('button', null, 'primary')
    const create = action === 'create'
    const summary = create && !leave
    const confirmOnly = ['cancel', 'return'].includes(action)
    const path = paths[page] + (create ? '' : '/' + Number(item.id) + '/' + action)
    const controller = new AbortController()
    const requestSignal = AbortSignal.any([signal, controller.signal])
    let draft
    let writing = false

    function field(title, key, type, choices) {
      const label = node('label', title)
      const input = node(type === 'datetime-local' ? 'input' : type)
      input.name = key
      input.required = true
      if (type === 'select') options(input, choices)
      if (type === 'datetime-local') input.type = type
      if (type === 'textarea') input.maxLength = create ? 4000 : 2000
      label.append(input)
      fields.append(label)
    }

    if (item) {
      const text = leave ? leaveTypes[item.leave_type] + '　' + date(item.start_time) + ' 至 ' + date(item.end_time)
        : item.title || item.content
      fields.append(node('p', '#' + item.id + '　' + text))
    }
    if (create && leave) {
      field('请假类型', 'leave_type', 'select', leaveTypes)
      field('开始时间（北京时间）', 'start_time', 'datetime-local')
      field('结束时间（北京时间）', 'end_time', 'datetime-local')
      field('请假事由', 'reason', 'textarea')
    } else if (summary) {
      field('反馈类型', 'ticket_type', 'select', ticketTypes)
      field('请说明具体情况和诉求', 'content', 'textarea')
    } else if (action === 'supplement') {
      field('补充说明', 'content', 'textarea')
    } else if (action === 'rate') {
      field('对处理结果的满意度', 'satisfaction', 'select',
        { 1: '1 分 · 很不满意', 2: '2 分 · 不满意', 3: '3 分 · 一般', 4: '4 分 · 满意', 5: '5 分 · 非常满意' })
      fields.querySelector('select').add(new Option('请选择评分', '', true, true), 0)
    } else {
      fields.append(node('p', action === 'cancel' ? '确认撤销这次申请？' : '请确认已经返校，销假后本次请假将结束。'))
    }

    function reset() {
      draft = confirmOnly ? { version: item.version } : null
      fields.disabled = false
      review.replaceChildren()
      status.textContent = ''
      change.hidden = true
      submit.textContent = confirmOnly ? '确认' + name : summary ? '预览摘要' : '核对信息'
      fields.querySelector('input, textarea, select')?.focus()
    }

    async function preview() {
      const body = Object.fromEntries(new FormData(form))
      for (const key in body) body[key] = body[key].trim()
      if (Object.values(body).some(value => !value)) {
        status.textContent = '请完整填写信息。'
        return
      }
      if (create && leave && body.end_time <= body.start_time) {
        status.textContent = '结束时间应晚于开始时间。'
        return
      }
      if (action === 'rate') body.satisfaction = Number(body.satisfaction)
      fields.disabled = true
      if (summary) {
        submit.textContent = '正在生成摘要…'
        const data = await api('/api/junqin/feedback/preview', { body, token, signal: requestSignal })
        if (!data?.summary || !data.category) throw new Error()
        review.append(node('strong', data.summary_source === 'dify' ? '[V1] M4-03 · Dify 摘要' : '本地规则摘要'),
          node('p', data.summary), node('b', '分类　' + data.category),
          node('p', '请对照原文核实。提交时会重新生成摘要和分类。'))
      } else review.append(node('p', '请核对以上信息，确认后提交。'))
      if (create) body.idempotency_key = crypto.getRandomValues(new Uint32Array(4)).join('-')
      else body.version = item.version
      draft = body
      change.hidden = false
      submit.textContent = '确认提交'
      buttons.scrollIntoView({ block: 'nearest' })
    }

    form.onsubmit = async event => {
      event.preventDefault()
      if (submit.disabled) return
      submit.disabled = change.disabled = true
      status.textContent = ''
      writing = !!draft
      close.disabled = writing
      try {
        if (!draft) return await preview()
        submit.textContent = '正在提交…'
        const saved = await api(path, { token, body: draft, signal: requestSignal })
        if (signal.aborted) return
        dialog.close()
        message.textContent = name + '成功。'
        if (summary && saved?.content) message.textContent += '最终分类与摘要　' + safeText(saved.category + ' · ' + saved.content)
        if (leave) filter.value = ''
        refresh()
        message.scrollIntoView({ block: 'nearest' })
      } catch (error) {
        if (requestSignal.aborted) return
        if (error.status === 401) return expire()
        if (error.status === 409) {
          dialog.close()
          message.textContent = '记录或办理条件已变化，请查看最新列表并重新核对。'
          refresh()
          message.scrollIntoView({ block: 'nearest' })
          return
        }
        if (!draft) reset()
        else submit.textContent = confirmOnly ? '确认' + name : '确认提交'
        status.textContent = error.reason ? '未提交。' + safeText(error.reason)
          : error.status === 422 ? '信息不符合要求，请检查填写内容。'
          : error.status === 403 ? '本次操作未获放行，请核对内容或联系老师。'
          : writing ? '提交结果未确认，请先刷新列表核实。' : '摘要生成失败，请稍后重试。'
        status.scrollIntoView({ block: 'nearest' })
      } finally {
        writing = false
        submit.disabled = change.disabled = close.disabled = false
      }
    }
    dialog.oncancel = event => { if (writing) event.preventDefault() }
    dialog.onclose = () => {
      controller.abort()
      dialog.remove()
    }
    buttons.append(submit, change, close)
    form.append(fields, review, status, buttons)
    dialog.append(node('h2', name), form)
    center.append(dialog)
    dialog.showModal()
    reset()
  }

  if (hasHub && domains.some(([key]) => key === page)) {
    return renderLifecycle(content, {
      page, profile, token, signal, publicMessage,
      links: available.filter(([key]) => ['leave','feedback','scores','progress'].includes(key))
    })
  }
  if (page === 'overview') return overview()
  if (leave || page === 'feedback') {
    if (leave) {
      filter.setAttribute('aria-label', '请假状态')
      options(filter, { '': '全部状态', ...leaveStates })
      filter.onchange = refresh
      bar.append(filter)
    }
    if (can(page + '.create')) {
      const name = leave ? '新建请假' : '提交反馈'
      bar.append(button(name, () => editRecord('create', name), 'primary'))
    }
    refresh()
  } else load(content, page, { scores, progress }[page])
}
