import { el, button, field, mask, stamp, ledger, load } from './ui.js'
export { manage } from './manage.js'

const todoLabels = {
  leave_approval: '请假审批', complaint_follow: '投诉跟进', confirmation: '信息确认',
  report_remind: '日报提交', custom: '其他事项', reception: '人工接待'
}
const priorities = { low: '低', medium: '中', normal: '普通', high: '高', urgent: '紧急' }
const leadStages = { new: '新线索', contacting: '跟进中', qualified: '有意向', signed: '已签约', lost: '已流失' }
const empty = text => el('p', 'empty', text)
const label = (names, key, fallback = '—') => Object.hasOwn(names, key) ? names[key] : fallback

// 只接受完整登记路径，不拼接任意查询参数，也不携带工作台凭据。
function target(path, ctx) {
  if (typeof path !== 'string') return
  const h5 = /^\/wechat_app\/h5\/\?view=(leave|feedback|scores)&id=[1-9]\d{0,19}$/.exec(path)
  const tab = /^\/workbench\/#manage\/(leave|feedback|scores|enroll)$/.exec(path)
  if (h5 || tab) {
    if (!ctx.allowsTab((h5 || tab)[1])) return
  } else if (!(path === '/workbench/#assistant' && ctx.can('assistant.chat'))) return
  const link = el('a', 'jump', h5 ? '查看详情' : '前往办理')
  link.href = path
  return link
}

function todoList(items, ctx) {
  if (!items.length) return empty('目前没有待处理的事项。')
  const rows = items.map(item => {
    if (item.todo_type === 'psych_alert') {
      return ['专属事项', '请在专属渠道查看', '—', '—', '—']
    }
    return [
      label(todoLabels, item.todo_type, '其他事项'),
      el('div', '', el('strong', '', mask(item.title)), target(item.target_url, ctx)),
      el('span', item.overdue ? 'danger' : '', stamp(item.due_time)),
      label(priorities, item.priority),
      item.overdue ? el('strong', 'danger', '已逾期') : item.status === 'in_progress' ? '处理中' : '待处理'
    ]
  })
  return ledger(['类别', '事项', '截止时间', '优先级', '状态'], rows)
}

export function today(root, ctx) {
  const counts = el('div')
  const todos = el('div')
  const messages = el('div')
  const notice = el('p', 'notice')
  notice.role = 'status'
  root.append(el('div', 'spread', counts, button('刷新', refresh)), notice,
    el('section', 'stack', el('h2', '', '待办事项'), todos),
    el('section', 'stack', el('h2', '', '站内消息'), messages))

  function message(item) {
    const actions = el('div', 'row', target(item.target_url, ctx))
    if (!item.read_time) {
      const read = button('标为已读', async () => {
        read.disabled = true
        try {
          await ctx.api('/api/wenhao/messages/' + encodeURIComponent(item.id) + '/read', { method: 'POST' })
          refresh()
        } catch (error) {
          if (!ctx.signal.aborted) notice.replaceChildren(el('span', 'danger', error.message))
          read.disabled = false
        }
      }, 'message.read')
      actions.append(read)
    }
    return el('li', 'spread',
      el('div', 'message',
        el('div', 'row', el('strong', '', mask(item.title)),
          el('small', item.read_time ? 'muted' : 'danger', item.read_time ? '已读' : '未读'),
          el('small', 'muted', stamp(item.sent))),
        el('p', '', mask(item.content))), actions)
  }

  function refresh() {
    notice.replaceChildren()
    load(counts, async () => {
      const { open, overdue, unread } = await ctx.api('/api/wenhao/todos/summary')
      return el('div', 'counts', ...[['待办', open], ['逾期', overdue], ['未读', unread]].map(
        ([name, value]) => el('span', '', name, el('strong', name === '逾期' && value ? 'danger' : '', value))))
    }, ctx.signal)
    load(todos, async () => todoList(await ctx.api('/api/wenhao/todos?closed=false&offset=0'), ctx), ctx.signal)
    load(messages, async () => {
      const items = await ctx.api('/api/wenhao/messages?offset=0')
      return items.length ? el('ul', 'inbox', ...items.map(message)) : empty('暂无站内消息。')
    }, ctx.signal)
  }
  refresh()
}

export function assistant(root, ctx) {
  const { chat } = ctx
  const history = el('div', 'transcript')
  history.role = 'log'
  history.setAttribute('aria-label', '对话记录')
  const notice = el('p', 'notice')
  notice.role = 'status'
  const input = Object.assign(el('textarea'), {
    rows: 3, required: true, maxLength: 4000, placeholder: '输入问题，按 Ctrl + Enter 发送'
  })
  const send = Object.assign(el('button', 'primary', '发送'), { type: 'submit' })
  const clear = button('清空会话', async () => {
    if (chat.pending) {
      clear.disabled = send.disabled = true
      try {
        await ctx.api('/api/junqin/dify/chat', { body: { query: '取消', pending_action: chat.pending } })
      } catch (error) {
        if (error.status !== 409) {
          notice.textContent = '取消失败，请稍后重试。'
          return
        }
      } finally { clear.disabled = send.disabled = false }
      chat.pending = null
    }
    chat.turns.length = 0
    chat.conversation = null
    input.value = ''
    notice.textContent = '已清空本页会话。'
    render()
    input.focus()
  })
  const form = el('form', 'stack')
  const prompts = el('div', 'row prompts')
  const questions = [
    ['feedback.view', '待处理工单'], ['feedback.view', '查看工单'],
    ['leave.view', ['team_leader', 'admin'].includes(ctx.role) && ctx.can('leave.approve')
      ? '待审请假' : '查看请假记录'],
    ['score.view', '查询学生成绩']
  ]
  for (const [permission, question] of questions) {
    if (ctx.can(permission)) prompts.append(button(question, () => {
      input.value = question
      form.requestSubmit()
    }))
  }
  form.append(el('div', 'spread chat-tools', prompts, clear), history, field('向企业助手提问', input),
    el('div', 'spread', notice, send))
  root.append(form)

  function render() {
    history.replaceChildren()
    for (const { query, answer, source } of chat.turns) {
      history.append(el('p', 'question', query),
        el('div', 'reply', el('span', source === 'dify' ? 'source' : 'source local',
          source === 'dify' ? 'Dify' : '本地规则'), el('p', '', answer)))
    }
    if (chat.pending?.stage === 'awaiting_confirm') {
      const controls = el('div', 'row')
      for (const text of ['确认执行', '取消']) {
        controls.append(button(text, () => {
          if (send.disabled) return
          input.value = text
          form.requestSubmit()
        }, '', text === '确认执行' ? 'primary' : ''))
      }
      history.lastElementChild.append(controls)
    }
    if (!chat.turns.length) history.append(empty('选择常用问题，或在下方输入你的问题。'))
    history.scrollTop = history.scrollHeight
  }
  render()
  input.onkeydown = event => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) {
      event.preventDefault()
      form.requestSubmit()
    }
  }
  form.onsubmit = async event => {
    event.preventDefault()
    if (send.disabled) return
    const query = input.value.trim()
    if (!query) {
      notice.textContent = '请先输入问题。'
      return input.focus()
    }
    for (const control of form.elements) control.disabled = true
    notice.textContent = '正在等待回复…'
    try {
      const result = await ctx.api('/api/junqin/dify/chat', { body: { query, conversation_id: chat.conversation, pending_action: chat.pending } })
      if (ctx.signal.aborted) return
      if (!result?.answer) throw new Error('未收到回复，请先核实办理结果。')
      chat.turns.push({ query: mask(query), answer: mask(result.answer), source: result.source })
      chat.pending = result.pending_action
      chat.conversation = result.conversation_id
      input.value = ''
      notice.replaceChildren()
      render()
    } catch (error) {
      if (error.status === 409) {
        chat.pending = null
        render()
      }
      if (!ctx.signal.aborted) notice.replaceChildren(el('span', 'danger', error.message))
    } finally {
      for (const control of form.elements) control.disabled = false
      if (!ctx.signal.aborted) input.focus()
    }
  }
}

function pageCount(items, total) {
  return el('p', 'muted', items.length < total ? '显示前 ' + items.length + ' 条，共 ' + total + ' 条' : '共 ' + total + ' 条')
}

export function leads(root, ctx) {
  return load(root, async () => {
    const { total, items } = await ctx.api('/api/zenan/leads')
    if (!items.length) return empty('目前没有可查看的客户。')
    const rows = items.map(({ id, customer_name, contact_info, education_level, intended_country,
      intended_major, source_channel, status, follow_stage }) => [
      '#' + id, mask(customer_name), mask(contact_info) || '—',
      mask(education_level), mask(intended_country), mask(intended_major), mask(source_channel),
      label(leadStages, follow_stage || status, mask(follow_stage || status))
    ])
    return el('div', 'stack', el('div', 'spread', el('h2', '', '意向客户'), pageCount(items, total)),
      ledger(['编号', '姓名', '联系方式', '学历', '意向国家', '意向专业', '来源', '跟进状态'], rows))
  }, ctx.signal)
}

function department({ org_name, manager_name, member_count, children }, depth = 0) {
  const info = el('div', 'spread', el('strong', '', mask(org_name)),
    el('span', 'muted', manager_name ? '负责人 ' + mask(manager_name) : '暂无负责人', '　', member_count ?? '—', ' 人'))
  if (!children?.length) return el('div', 'leaf', info)
  const node = el('details', '', el('summary', '', info),
    el('div', 'branches', ...children.map(child => department(child, depth + 1))))
  node.open = depth === 0
  return node
}

export function org(root, ctx) {
  const tree = el('div')
  const reports = el('div')
  root.append(el('section', 'stack', el('h2', '', '部门架构'), tree),
    el('section', 'stack', el('h2', '', '当前正式报告'), reports))
  load(tree, async () => {
    const nodes = await ctx.api('/api/junjie/org/tree')
    return nodes.length ? el('div', 'tree', ...nodes.map(node => department(node))) : empty('暂无部门记录。')
  }, ctx.signal)
  load(reports, async () => {
    const { items, total } = await ctx.api('/api/junjie/report/reports?is_formal=1&is_current=1')
    if (!items.length) return empty('暂无当前正式报告。')
    const rows = items.map(item => [
      mask(item.report_title), mask(item.department_scope || '全公司'),
      stamp(item.period_start) + ' 至 ' + stamp(item.period_end), item.version_no
    ])
    return el('div', 'stack', pageCount(items, total), ledger(['报告名称', '部门', '统计周期', '版本'], rows))
  }, ctx.signal)
}

const behaviors = { normal: '正常', timeout: '模拟超时', error: '模拟失败' }
const modes = { LOCAL_MOCK: '本地模拟', WECHAT_SANDBOX: '微信测试号', REMOTE_HTTP: '远程接口' }
const states = {
  healthy: '正常', unhealthy: '异常', pending: '待执行', retrying: '重试中', success: '成功',
  failed: '失败', unreconciled: '待对账', matched: '一致', mismatch: '不一致'
}
const integrationPath = '/api/junqin/integration/'
const connectorNames = {
  crm: '客户管理', academic: '教务系统', oa: '办公审批', wechat_mp: '微信公众号', sms_email: '短信与邮件'
}

function state(key) {
  const warning = ['unhealthy', 'failed', 'mismatch'].includes(key)
  return el('span', warning ? 'danger' : '', label(states, key, '尚未检查'))
}

export function integration(root, ctx) {
  if (ctx.role !== 'admin' || !ctx.can('integration.manage')) return
  const channels = el('div')
  const logs = el('div')
  const notice = el('p', 'notice')
  notice.role = 'status'
  const reconcile = button('对账补偿', () => confirmAction('对账补偿',
    '将核对所有通道的回执，并将符合条件的失败任务重新入队。请先恢复故障通道。', async () => {
      const { matched, mismatch, requeued } = await ctx.api(integrationPath + 'reconcile', { method: 'POST' })
      return '一致 ' + matched + ' 条，不一致 ' + mismatch + ' 条，其中重新入队 ' + requeued + ' 条。'
    }), 'integration.manage', 'primary')
  root.append(el('div', 'spread', el('h2', '', '通道状态'), el('div', 'row', button('刷新', refresh), reconcile)),
    notice, channels, el('section', 'stack', el('h2', '', '同步流水'), logs))

  function confirmAction(title, description, write) {
    const dialog = el('dialog')
    dialog.setAttribute('aria-label', title)
    const cancel = button('取消', () => dialog.close())
    const commit = button('确认' + title, async () => {
      if (commit.disabled) return
      commit.disabled = cancel.disabled = true
      commit.textContent = '正在提交…'
      dialog.oncancel = event => event.preventDefault()
      try {
        notice.textContent = await write()
      } catch (error) {
        notice.replaceChildren(el('span', 'danger', error.message))
      } finally {
        dialog.close()
        if (!ctx.signal.aborted) refresh()
      }
    }, 'integration.manage', 'primary')
    dialog.append(el('div', 'stack', el('h2', '', title), el('p', '', description), el('div', 'row', cancel, commit)))
    dialog.onclose = () => dialog.remove()
    root.append(dialog)
    dialog.showModal()
  }

  function connector(row) {
    const code = row.connector_code
    const name = mask(row.connector_name || code)
    const select = el('select')
    select.setAttribute('aria-label', name + ' 故障模拟')
    for (const [value, title] of Object.entries(behaviors)) select.add(new Option(title, value))
    select.value = row.sim_behavior
    select.onchange = () => {
      const sim_behavior = select.value
      select.value = row.sim_behavior
      if (sim_behavior === row.sim_behavior) return
      confirmAction('切换模式', name + '将切换为「' + behaviors[sim_behavior] + '」。此设置会影响后续任务，仅限隔离环境演示。', async () => {
        await ctx.api(integrationPath + 'connectors/' + encodeURIComponent(code), { method: 'PATCH', body: { sim_behavior } })
        return name + '已切换为「' + behaviors[sim_behavior] + '」。'
      })
    }
    const probe = button('手动探测', () => confirmAction('探测', '向' + name + '提交一次探测任务。', async () => {
      const key = 'web-' + crypto.getRandomValues(new Uint32Array(4)).join('-')
      const job = await ctx.api(integrationPath + 'sync', { body: { connector_code: code, idempotency_key: key } })
      return '探测任务 #' + job.id + ' 已提交，请刷新流水查看执行结果。'
    }), 'integration.manage')
    return [
      el('div', '', el('strong', '', name), el('p', 'muted', label(modes, row.mode))),
      row.enabled === 0 || row.enabled === false ? '已停用' : state(row.last_health_status),
      stamp(row.last_health_check_at), row.pending_count, row.failed_count, select, probe
    ]
  }

  function refresh() {
    load(channels, async () => {
      const { connectors } = await ctx.api(integrationPath + 'health')
      return connectors.length
        ? ledger(['通道', '健康状态', '上次检查', '待执行', '失败', '故障模拟', '操作'], connectors.map(connector))
        : empty('暂无已配置的通道。')
    }, ctx.signal)
    load(logs, async () => {
      const items = await ctx.api(integrationPath + 'logs')
      if (!items.length) return empty('暂无同步流水。')
      return ledger(['流水号', '通道', '更新时间', '执行状态', '重试次数', '对账结果'],
        items.map(item => ['#' + item.id, label(connectorNames, item.connector_code, mask(item.connector_code)), stamp(item.update_time || item.create_time),
          state(item.status), item.retry_count, state(item.reconcile_status)]))
    }, ctx.signal)
  }
  refresh()
}
