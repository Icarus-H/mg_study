import { el, button, field, mask, stamp, ledger, load } from './ui.js'

const leavePath = '/api/junqin/leave/requests'
const ticketsPath = '/api/junqin/feedback/tickets'
const scoresPath = '/api/junqin/scores'
const enrollPath = '/api/junqin/workbench/students/enroll'
const leaveStates = {
  pending: '待审批', approved: '已批准', rejected: '已驳回', cancelled: '已撤销', returned: '已销假'
}
const ticketStates = { pending: '待受理', processing: '处理中', resolved: '已解决', closed: '已结案' }
const nextState = { pending: 'processing', processing: 'resolved', resolved: 'closed' }

function select(name, options) {
  const control = el('select')
  control.name = name
  for (const [value, label] of Object.entries(options)) control.add(new Option(label, value))
  return control
}

function input(name, maxLength, required = false) {
  return Object.assign(el(maxLength > 255 ? 'textarea' : 'input'), { name, maxLength, required })
}

function summary(rows) {
  return el('div', 'stack', ...rows.map(([label, value]) =>
    el('div', 'row', el('strong', '', label), mask(String(value ?? '')) || '—')))
}

function editor(ctx, title) {
  const dialog = el('dialog')
  dialog.setAttribute('aria-label', title)
  const body = el('div', 'stack')
  dialog.append(el('div', 'stack', el('div', 'spread', el('h2', '', title),
    button('取消', () => dialog.close())), body))
  dialog.onclose = () => dialog.remove()
  ctx.root.append(dialog)
  dialog.showModal()
  return { dialog, body }
}

// 核对时移除编辑表单。返回修改或提交失败均丢弃本次确认，禁止重用旧令牌。
function workflow(ctx, { fields, action, preview, confirm, done }) {
  const box = el('div', 'stack')
  const submit = Object.assign(el('button', 'primary', '预览核对'), { type: 'submit' })
  if (action) submit.dataset.action = action
  const form = el('form', 'stack', ...fields, el('div', 'row', submit))
  form.autocomplete = 'off'
  const notice = el('div', 'danger')
  notice.setAttribute('role', 'alert')
  const edit = (message = '') => {
    notice.textContent = message
    box.replaceChildren(form, notice)
    form.querySelector('input, textarea, select')?.focus()
  }
  box.append(form, notice)
  form.onsubmit = async event => {
    event.preventDefault()
    if (submit.disabled) return
    const data = {}
    for (const [key, value] of new FormData(form)) data[key] = value.trim()
    if ([...form.elements].some(control => control.required && !data[control.name])) {
      notice.textContent = '请填写必填项，内容不能只有空格。'
      return
    }
    notice.textContent = ''
    submit.disabled = true
    submit.textContent = '正在核对…'
    const controls = [...form.querySelectorAll('input, textarea, select')]
    controls.forEach(control => { control.disabled = true })
    try {
      const { review, write, expiresAt } = await preview(data)
      if (ctx.signal.aborted || !box.isConnected) return
      const back = button('返回修改', () => edit())
      const commit = button(confirm, async () => {
        if (commit.disabled || !commit.isConnected) return
        if (expiresAt && Date.now() >= expiresAt) return edit('预览已过期，请重新核对。')
        commit.disabled = back.disabled = true
        commit.textContent = '提交中…'
        const dialog = box.closest('dialog')
        if (dialog) {
          dialog.oncancel = event => event.preventDefault()
          dialog.querySelector('button').disabled = true
        }
        try {
          const result = await write()
          if (ctx.signal.aborted) return
          dialog?.close()
          done(result)
        } catch (error) {
          if (ctx.signal.aborted) return
          if (dialog) {
            dialog.oncancel = null
            dialog.querySelector('button').disabled = false
          }
          edit(error.message)
        }
      }, action, 'primary')
      const title = el('h3', '', '提交前核对')
      title.tabIndex = -1
      box.replaceChildren(el('section', 'review stack', title, review, el('div', 'row', back, commit)))
      title.focus()
    } catch (error) {
      if (!ctx.signal.aborted) notice.textContent = error.message
    } finally {
      controls.forEach(control => { control.disabled = false })
      submit.disabled = false
      submit.textContent = '预览核对'
    }
  }
  return box
}

async function revision(ctx, path, body, approval) {
  const { before, after, preview_token, expires_in } = await ctx.api(path + '/preview', { method: 'POST', body })
  if (!preview_token || !before || !after) throw new Error('未取得有效预览，请刷新列表后重试。')
  const display = item => approval
    ? [leaveStates[item.status], item.approval_comment || '未填意见']
    : [item.score, item.remark || '未填备注']
  const review = el('div', 'stack',
    ledger(['变更', ...(approval ? ['审批状态', '审批意见'] : ['分数', '备注'])], [
      ['变更前', ...display(before).map(value => mask(String(value ?? '—')))],
      ['变更后', ...display(after).map(value => mask(String(value ?? '—')))]
    ]),
    el('small', 'muted', '预览凭证（' + expires_in + ' 秒内有效） ', el('code', '', preview_token)))
  return {
    review, expiresAt: Date.now() + expires_in * 1000,
    write: () => ctx.api(path + (approval ? '/approve' : ''), {
      method: approval ? 'POST' : 'PUT', body: { ...body, preview_token }
    })
  }
}

function approval(ctx, item) {
  const { body } = editor(ctx, '审批请假单 #' + item.id)
  const status = select('status', { approved: '批准', rejected: '驳回' })
  const opinion = input('approval_comment', 512)
  status.onchange = () => { opinion.required = status.value === 'rejected' }
  body.append(summary([['学生', item.student_name], ['请假时间', period(item)], ['事由', item.reason]]),
    workflow(ctx, {
      action: 'leave.approve', confirm: '确认审批',
      fields: [field('审批决定', status), field('审批意见（驳回时必填）', opinion)],
      preview: data => revision(ctx, leavePath + '/' + item.id, { version: item.version, ...data }, true),
      done: result => ctx.refresh('请假单 #' + item.id + ' ' + leaveStates[result.status])
    }))
}

function period(item) {
  return stamp(item.start_time) + ' 至 ' + stamp(item.end_time)
}

function leaves(ctx, items) {
  const kinds = { personal: '事假', sick: '病假', emergency: '紧急假' }
  const rows = items.map(item => [
    '#' + item.id, mask(item.student_name), period(item),
    el('div', '', el('strong', '', kinds[item.leave_type] || '请假'), el('p', '', mask(item.reason))),
    el('div', '', leaveStates[item.status] || '—',
      item.approval_comment && el('p', 'muted', mask(item.approval_comment))),
    item.status === 'pending' && ctx.can('leave.approve') &&
      button('审批', () => approval(ctx, item), 'leave.approve')
  ])
  return records(['单号', '学生', '起止时间', '类型与事由', '状态'], rows, '当前条件下没有请假申请。')
}

function follow(ctx, item, action) {
  const { body } = editor(ctx, '跟进工单 #' + item.id)
  const status = nextState[item.status]
  const fields = status === 'resolved' ? [field('处理方案（必填）', input('solution', 4000, true))] : []
  const change = ticketStates[item.status] + ' → ' + ticketStates[status]
  body.append(summary([['学生', item.student_name], ['工单', item.title], ['详情', item.detail || item.content],
    ['状态', change]]), workflow(ctx, {
    action, fields, confirm: '确认跟进',
    preview: ({ solution = '' }) => ({
      review: summary([['变更后', ticketStates[status]], ['处理方案', solution || item.solution]]),
      write: () => ctx.api(ticketsPath + '/' + item.id, {
        method: 'PATCH', body: { version: item.version, status, solution }
      })
    }),
    done: () => ctx.refresh('工单 #' + item.id + ' ' + ticketStates[status])
  }))
}

function tickets(ctx, items) {
  const rows = items.map(item => {
    const escalated = item.escalated_level >= 2
    const action = escalated ? 'feedback.escalated_follow' : 'feedback.follow'
    return [
      '#' + item.id, mask(item.student_name),
      el('div', '', el('strong', '', mask(item.title)), el('p', '', mask(item.content)),
        item.solution && el('p', 'muted', '处理方案　', mask(item.solution))),
      stamp(item.due_time),
      el('div', '', ticketStates[item.status] || '—', escalated && el('p', 'danger', '已升级')),
      nextState[item.status] && ctx.can(action) &&
        button(escalated ? '升级跟进' : '跟进', () => follow(ctx, item, action), action)
    ]
  })
  return records(['单号', '学生', '工单摘要', '处理期限', '状态'], rows, '目前没有可查看的工单。')
}

function scoreEditor(ctx, item) {
  const { body } = editor(ctx, item ? '修改成绩 #' + item.id : '录入成绩')
  load(body, async () => {
    const fields = []
    const points = Object.assign(el('input'), {
      name: 'score', type: 'number', min: '0', max: '100', step: '0.01', required: true, value: item?.score ?? ''
    })
    let student
    if (item) {
      fields.push(summary([['学生', item.student_name], ['课程', item.course_name], ['学期', item.semester]]))
    } else {
      const options = await ctx.api('/api/junqin/students')
      if (!options.length) return el('p', 'empty', '当前没有可录入成绩的在读学生。')
      student = select('student_id', { '': '选择学生' })
      student.required = true
      for (const row of options) {
        student.add(new Option(mask(row.real_name + ' · ' + (row.student_no || '#' + row.id)), row.id))
      }
      fields.push(field('学生', student), el('div', 'fields',
        field('课程名称', input('course_name', 128, true)), field('学期', input('semester', 32, true))))
    }
    fields.push(field('成绩（0–100）', points), field(item ? '改分原因（必填）' : '备注（选填）',
      input('remark', 255, Boolean(item))))
    return workflow(ctx, {
      fields, action: item ? 'score.edit' : 'score.create', confirm: item ? '确认改分' : '确认录入',
      preview: data => {
        data.score = Number(data.score)
        if (item) return revision(ctx, scoresPath + '/' + item.id, { version: item.version, ...data }, false)
        data.student_id = Number(data.student_id)
        return {
          review: summary([['学生', student.selectedOptions[0].text], ['课程', data.course_name],
            ['学期', data.semester], ['成绩', data.score], ['备注', data.remark]]),
          write: () => ctx.api(scoresPath, { method: 'POST', body: data })
        }
      },
      done: () => ctx.refresh(item ? '成绩已更新。' : '成绩已录入。')
    })
  }, ctx.signal)
}

function scores(ctx, items) {
  const rows = items.map(item => [
    mask(item.student_name), mask(item.course_name), mask(item.semester), item.score ?? '—',
    mask(item.remark || '—'), ctx.can('score.edit') && button('改分', () => scoreEditor(ctx, item), 'score.edit')
  ])
  return records(['学生', '课程', '学期', '成绩', '备注'], rows, '目前没有成绩记录。')
}

function records(headers, rows, empty) {
  if (!rows.length) return el('p', 'empty', empty)
  if (rows.some(row => row.at(-1))) headers.push('操作')
  else rows.forEach(row => row.pop())
  return ledger(headers, rows)
}

function receipt(ctx, result) {
  const panel = el('section', 'review stack')
  if (result.binding_code) {
    const notice = el('span', 'muted')
    notice.setAttribute('role', 'status')
    const copy = button('复制绑定码', async () => {
      try {
        await navigator.clipboard.writeText(result.binding_code)
        notice.textContent = '已复制，请安全交给本人。'
      } catch {
        notice.textContent = '浏览器未允许复制，请手动选中绑定码复制。'
      }
    })
    panel.append(el('h3', '', '绑定码已签发'), summary([['手机号', result.phone], ['有效期至', stamp(result.expire_time)]]),
      el('p', 'danger', '绑定码仅在本页显示一次，请交给本人后关闭。'),
      el('div', 'row', el('code', '', result.binding_code), copy, notice))
  } else {
    panel.append(el('h3', '', '签约完成，学籍已关联'), summary([['学生', result.real_name], ['账号 ID', result.user_id]]))
  }
  panel.append(button('关闭回执', () => enroll(ctx)))
  panel.tabIndex = -1
  ctx.root.replaceChildren(panel)
  panel.focus()
}

function enroll(ctx) {
  const user = Object.assign(input('user_id', 16), { inputMode: 'numeric', pattern: '[1-9][0-9]*' })
  const phone = Object.assign(input('phone', 11), { type: 'tel', pattern: '1[3-9][0-9]{9}' })
  const study = [
    ['student_no', '学号', 32], ['school', '学校', 128], ['major', '专业', 128],
    ['grade', '年级', 32], ['abroad_country', '留学国家', 64]
  ]
  const mode = select('mode', { code: '仅签发绑定码', direct: '直接关联学籍' })
  const fields = [
    el('p', 'muted', '账号 ID 或手机号至少填写一项。未注册的手机号只可预发绑定码。'),
    el('div', 'fields', field('办理方式', mode), field('潜客账号 ID', user), field('手机号', phone)),
    el('h3', '', '学籍信息（选填）'),
    el('div', 'fields', ...study.map(([key, label, limit]) => field(label, input(key, limit))))
  ]
  ctx.root.replaceChildren(workflow(ctx, {
    fields, confirm: '确认办理',
    preview: async data => {
      if (!data.user_id && !data.phone) throw new Error('请填写潜客账号 ID 或手机号。')
      const body = { issue_binding_code_only: data.mode === 'code' }
      if (data.user_id) {
        body.user_id = Number(data.user_id)
        if (!Number.isSafeInteger(body.user_id)) throw new Error('请核对账号 ID。')
      }
      if (data.phone) body.phone = data.phone
      for (const [key] of study) if (data[key]) body[key] = data[key]
      const draft = await ctx.api(enrollPath, { method: 'POST', body: { ...body, preview_only: true } })
      if (!draft.preview_only || draft.issue_binding_code_only !== body.issue_binding_code_only) {
        throw new Error('核对信息不完整，请核实办理方式与对象。')
      }
      return {
        review: summary([['办理方式', mode.selectedOptions[0].text], ['姓名', draft.real_name],
          ['账号 ID', draft.user_id ?? '未注册'], ['手机号', draft.phone],
          ...study.filter(([key]) => body[key]).map(([key, label]) => [label, draft[key]])]),
        write: () => ctx.api(enrollPath, { method: 'POST', body: { ...body, preview_only: false } })
      }
    },
    done: result => receipt(ctx, result)
  }))
}

export function manage(root, ctx) {
  const view = { ...ctx, root }
  if (ctx.tab === 'enroll') return enroll(view)
  const [path, render] = {
    leave: [leavePath, leaves], feedback: [ticketsPath, tickets], scores: [scoresPath, scores]
  }[ctx.tab]
  const tools = el('div', 'row')
  const notice = el('div', 'notice')
  notice.setAttribute('role', 'status')
  const filter = select('status', { '': '全部状态', ...leaveStates })
  if (ctx.tab === 'leave') {
    filter.onchange = () => view.refresh()
    tools.append(field('请假状态', filter))
  }
  if (ctx.tab === 'scores' && ctx.can('score.create')) {
    tools.append(button('录入成绩', () => scoreEditor(view), 'score.create', 'primary'))
  }
  tools.append(button('刷新列表', () => view.refresh()))
  const content = el('div')
  root.append(el('div', 'stack', tools, notice, content))
  view.refresh = (message = '') => {
    notice.textContent = message
    const current = el('div')
    content.replaceChildren(current)
    const query = ctx.tab === 'leave' && filter.value ? '?status=' + filter.value : ''
    load(current, async () => render(view, await ctx.api(path + query)), ctx.signal)
  }
  view.refresh()
}
