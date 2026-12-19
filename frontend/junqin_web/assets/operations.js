import { esc, icon, action, date, roles, options, empty, badge, states } from './ui.js'

const plane = `<svg class="desk-plane" viewBox="0 0 168 98" aria-hidden="true">
  <path d="M17 84c33 5 56-12 43-24-11-10-26 5-12 14 9 6 25 1 40-11" fill="none"
    stroke="#8ca8ec" stroke-width="2" stroke-linecap="round" stroke-dasharray="3 6" />
  <path fill="#eaf2ff" d="M15 54a8 8 0 0 1 9-8 12 12 0 0 1 23 0 9 9 0 0 1 9 8zm100 27a9 9 0 0 1 10-8 14 14 0 0 1 27-1 9 9 0 0 1 11 9Z"/>
  <path fill="#a5c0ff" d="m48 37 91-27-57 42Z"/><path fill="#345eea" d="m82 52 57-42-27 61Z"/>
  <path fill="#5883ed" d="m72 47 67-37-57 42-4 14Z"/><path fill="#1f419e" d="m78 66 4-14 9 6Z"/>
  <path stroke="#ffc562" stroke-linecap="round" stroke-width="3" d="M59 12v10m-5-5h10m80 29v6m-3-3h6"/>
</svg>`

function questions({ role, views, compact }) {
  const student = role === 'student'
  const prompts = student
    ? [['leave', '我的请假进度'], ['feedback', '查询投诉工单'], ['scores', '我的成绩']]
    : [['leave', '请假列表'], ['feedback', '投诉工单'], ['scores', '成绩查询']]
  return prompts.filter(([kind]) => Object.hasOwn(views,kind) && !(student && compact && kind === 'scores'))
}

function messageText(message, views) {
  const text = esc(message.text)
  if (message.source !== 'dify') return text
  return text.replace(/\[打开表单\]\(\/wechat_app\/h5\/\?view=(leave|feedback|scores)\)/g,
    (_, view) => Object.hasOwn(views, view) ? '<a href="/wechat_app/h5/?view=' + view + '">打开表单</a>' : '')
}

export function chat(s) {
  const prompts = questions(s)
  const name = esc(s.user.real_name)
  const loading = s.loading ? 'disabled' : ''
  const suggestions = prompts.map(([glyph, q]) => action('question',
    (s.compact ? '' : icon(glyph, 17)) + q, 'soft', `data-value="${q}" ${loading}`)).join('')
  const dialogue = s.messages.map(m => `<div class="bubble ${m.mine ? 'mine' : ''}">
    <p>${messageText(m, s.views)}</p>
    ${m.source ? `<small>${m.source === 'dify' ? 'Dify' : '本地智能助手'}</small>` : ''}
  </div>`).join('') + (s.loading ? '<p class="hint">正在查询…</p>' : '')
  const composer = `<form data-form="chat">
    <input name="query" autocomplete="off" required maxlength="2000" aria-label="对话内容"
      placeholder="输入你的问题…" ${loading}>
    <button type="submit" class="primary" aria-label="发送" ${loading}>${icon('send')}</button>
  </form>`
  if (s.compact) {
    return `<section class="chat">
      <div class="messages" aria-live="polite">
        <div class="intro"><img src="/junqin_web/assets/logo.svg" alt="" width="36" height="36">
          <p>${name}，你好！可以询问${prompts.map(([, q]) => q).join('、')}。</p></div>
        ${dialogue}</div>
      <div class="suggestions">${suggestions}</div>${composer}
    </section>`
  }
  const fresh = !s.messages.length
  return `<section class="panel desk-chat">
    <header><h1>${icon('chat', 24)} Dify 助手</h1>
      ${action('reset-chat', icon('add', 16) + '新对话', 'outline', loading)}
    </header>
    <div class="messages" role="log" aria-label="对话记录" aria-live="polite">
      ${fresh ? `<div class="desk-greeting">${plane}
        <h2>${name}，今天想查什么？</h2>
        <p>当前以${esc(roles[s.role])}身份查询${s.role === 'student' ? '本人的记录' : s.role === 'employee' ? '分派给你的工单' : '权限范围内的学生记录'}。</p>
      </div>` : dialogue}
    </div>
    <div class="desk-prompt"><div class="desk-questions">${suggestions}</div>${composer}</div>
  </section>`
}

const sim = { normal: '正常', timeout: '模拟超时', error: '模拟报错' }
const channels = { crm: 'user', academic: 'manage', oa: 'file', wechat_mp: 'wechat', sms_email: 'feedback' }
const modes = { LOCAL_MOCK: '本地模拟', WECHAT_SANDBOX: '微信测试号', REMOTE_HTTP: '远程接口' }
const services = {
  student_admin_service: '请假', student_feedback_ticket: '工单', student_score: '成绩',
  notification_log: '通知', manual: '手动同步',
}
const actions = {
  approve: '审批', create: '新建', resolved: '解决', closed: '结案', notify: '发送', probe: '探测',
}

function connector(c) {
  const code = esc(c.connector_code)
  const state = c.enabled ? c.last_health_status || 'unknown' : 'disabled'
  return `<li class="ops-connector">
    <div class="ops-name">
      <span class="ops-symbol">${icon(channels[c.connector_code], 20)}</span>
      <div><strong>${esc(c.connector_name)}</strong><small>${code} · ${esc(modes[c.mode] || c.mode)}</small></div>
    </div>
    <div class="ops-health">${badge(state, state === 'disabled' ? '已停用' : '')}
      ${c.last_health_check_at ? `<small>${date(c.last_health_check_at)}</small>` : ''}</div>
    <div class="ops-counts">
      <span><b>${Number(c.success_count)}</b> 成功</span>
      <span><b>${Number(c.pending_count)}</b> 等待</span>
      <span ${c.failed_count ? 'class="ops-error"' : ''}><b>${Number(c.failed_count)}</b> 失败</span>
    </div>
    <select aria-label="${code} 故障模拟" data-connector="${code}" data-behavior="${esc(c.sim_behavior)}">
      ${options(sim, c.sim_behavior)}</select>
    ${action('sync', '触发同步', 'soft', `data-value="${code}"`)}
  </li>`
}

export function integrations(connectors, logs) {
  const failed = connectors.reduce((n, c) => n + Number(c.failed_count), 0)
  return `<div class="ops">
    <header class="ops-title"><h1>系统集成</h1>
      <div>${action('scan', icon('time', 17) + ' 立即扫库', 'outline')}
        ${action('reconcile', icon('sync', 17) + ' 对账补偿')}</div>
    </header>
    <section class="panel ops-panel">
      <header><h2>通道健康</h2>${action('reload', icon('sync', 15) + ' 刷新', 'quiet')}</header>
      ${failed ? `<p class="ops-alert">${icon('emergency', 17)}
        ${failed} 条同步失败。恢复通道后，点击「对账补偿」重新发送。</p>` : ''}
      <div class="ops-connect-grid ops-labels" aria-hidden="true"><span>连接器</span>
        <span>最近检测</span><span>任务统计</span><span>故障模拟</span><span>操作</span></div>
      <ul>${connectors.map(connector).join('')}</ul>
    </section>
    <section class="panel ops-panel">
      <header><h2>同步流水</h2>${logs.length ? '<small>展开查看每次尝试的结果</small>' : ''}</header>
      <div id="logs">${logTable(logs)}</div>
    </section>
  </div>`
}

function receipt(row) {
  const origin = services[row.biz_type] || row.biz_type
  const title = row.biz_type === 'manual' ? origin :
    `${origin} #${row.biz_id} · ${actions[row.action] || row.action}`
  const history = (row.attempt_log || []).map(step => `<li>
    <span>第 ${Number(step.attempt)} 次</span>
    <time>${esc(String(step.at || '').replace('T', ' ').slice(0, 19))}</time>
    <span>${Number(step.latency_ms)} ms</span>
    <span>${esc(states[step.status] || step.status)}</span>
    ${step.error ? `<span class="ops-error">${esc(step.error)}</span>` : ''}</li>`).join('')
  return `<details class="ops-receipt" data-id="${Number(row.id)}">
    <summary>
      <span class="ops-origin"><strong>${esc(title)}</strong>
        ${row.error_message ? `<small class="ops-error">${esc(row.error_message)}</small>` : ''}</span>
      <span class="ops-code">${esc(row.connector_code)}</span>
      <time>${date(row.update_time)}</time>
      <span class="ops-attempts">${Number(row.attempt_count)} 次</span>
      <span class="ops-latency">${row.latency_ms == null ? '—' : Number(row.latency_ms) + ' ms'}</span>
      ${badge(row.status, row.status === 'pending' ? '待同步' : '')}
      ${badge(row.reconcile_status)}${icon('down', 16)}
    </summary>
    <div class="ops-history">
      <p>流水 #${Number(row.id)}　幂等键摘要 ${esc(row.key_hint)}</p>
      ${history ? `<ol>${history}</ol>` : '等待首次发送'}
    </div>
  </details>`
}

export function logTable(logs) {
  if (!logs.length) return empty('选择一个通道触发同步，查看处理结果。', 'sync')
  return `<div class="ops-log-grid ops-labels" aria-hidden="true">
    <span>业务</span><span>连接器</span><span>更新时间</span><span>尝试</span>
    <span>最近耗时</span><span>同步</span><span>对账</span>
  </div>${logs.map(receipt).join('')}`
}
