const paths = {
  search: 'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0Zm-2.2 5.3L21.5 21.5',
  sort: 'M3 7l4-4 4 4M7 3v18m6-4 4 4 4-4M17 21V3',
  sidebar: 'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Zm4 0v16',
  home: 'M3 10l9-7 9 7v9a2 2 0 0 1-2 2h-5v-7h-4v7H5a2 2 0 0 1-2-2Z',
  swap: 'M3 7h17l-4-4m5 14H4l4 4',
  users: 'M13 8a4 4 0 1 0-8 0 4 4 0 1 0 8 0M2 20a7 6 0 0 1 14 0M16 4q6 3 0 8m2 3q4 1 4 5',
  headset: 'M3 15v-4a9 9 0 0 1 18 0v5q0 5-6 5h-3M3 12h4v6H5q-2 0-2-2Zm18 0h-4v6h2q2 0 2-2Z',
  building: 'M3 21h18M5 21V4h10v17m0-13h4v13M9 8h2m-2 4h2m-2 4h2',
  report: 'M3 3v18h18M8 16v-4m5 4V5m5 11V8',
  book: 'M3 5q5-2 9 1 4-3 9-1v14q-5-2-9 1-4-3-9-1Zm9 1v14',
  external: 'M10 5H5q-2 0-2 2v12q0 2 2 2h12q2 0 2-2v-5M10 14 21 3m-9 0h9v9',
  records: 'M8 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M8 3h8v4H8Zm0 9h8m-8 4h5',
  month: 'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM8 3v4m8-4v4M3 10h18m-13 4h.1m4 0h.1m3.9 0h.1M8 17h.1m4 0h.1',
  login: 'M14 4h5q2 0 2 2v12q0 2-2 2h-5M3 12h12l-5-5m5 5-5 5',
  info: 'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 11v6m0-10v.5',
  leave: 'M4 5h16v16H4zM8 3v4m8-4v4M4 10h16M9 15l2 2 4-4',
  feedback: 'M18 4H6q-3 0-3 3v8q0 3 3 3h1v3l5-3h6q3 0 3-3V7q0-3-3-3ZM8 9h8m-8 4h4',
  manage: 'M2 8l10-5 10 5-10 5L2 8zm4 2v6q6 5 12 0v-6m4-2v8',
  scores: 'M5 3h14v18l-7-3-7 3zM9 8h6m-6 4h4',
  integration: 'M9 8H6a3 3 0 0 0 0 6h3m6-5h3a3 3 0 0 1 0 6h-3M9 4h6v6H9zM9 14h6v6H9z',
  chat: 'M11 3Q12 12 20 13 12 14 11 22 10 14 2 13 10 12 11 3zm8-1v6m-3-3h6',
  wechat: 'M8 16H7l-4 2 1-4C-1 8 4 3 10 3q7 0 8 6M9 15c0-7 13-7 13 0q0 3-2 4l1 3-4-2c-5 1-8-2-8-5M7 8h.1M12 8h.1M13 14h.1M18 14h.1',
  user: 'M12 3a4 4 0 1 1 0 8 4 4 0 0 1 0-8zm-8 18a8 7 0 0 1 16 0',
  bell: 'M5 10a7 7 0 0 1 14 0q0 4 2 6 0 2-2 2H5q-2 0-2-2 2-2 2-6ZM10 21q2 1.5 4 0M12 3V2',
  add: 'M4 12h16M12 4v16', close: 'M5 5l14 14M5 19 19 5',
  arrow: 'M9 5l7 7-7 7', back: 'M15 5l-7 7 7 7', down: 'M5 9l7 7 7-7',
  menu: 'M3 6h18M3 12h18M3 18h18', more: 'M5 12h.2m7 0h.2m7 0h.2',
  sick: 'M5 8h14a2 2 0 0 1 2 2v10H3V10a2 2 0 0 1 2-2zm4 0V4h6v4m-3 3v6m-3-3h6',
  personal: 'M3 8h18v12H3zm6 0V4h6v4M3 12q9 4 18 0m-9 2v2',
  emergency: 'M12 3 2 20h20zM12 9v4m0 3v.2',
  time: 'M21 12A9 9 0 1 1 3 12a9 9 0 1 1 18 0M12 7v5l3 2',
  sync: 'M20 4v6h-6M4 20v-6h6m-6-5q6-12 16 0M4 15q10 12 16 0',
  send: 'M21 3 3 11l8 2 2 8zM11 13 21 3', check: 'M4 12l5 5L20 6',
  lock: 'M5 10h14v11H5zm3-1V7a4 4 0 0 1 8 0v2m-4 5v3',
  file: 'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6m-6 4h4',
  signal: 'M4 17v1m5-5v5m5-9v9m5-13v13',
}

export function icon(name, size = 19) {
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width="${name === 'more' ? 4 : 1.8}" stroke-linecap="round" stroke-linejoin="round">
    <path d="${paths[name] || paths.file}"/></svg>`
}

export const $ = selector => document.querySelector(selector)
export const esc = value => String(value ?? '').replace(/[&<>"']/g,
  char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char])
export const date = value => value ? esc(String(value).replace('T', ' ').slice(0, 16)) : '—'
export const pad = n => String(n).padStart(2, '0')
export const stamp = d => `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}`
export const key = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b =>
  b.toString(16).padStart(2, '0')).join('')

export const roles = { student: '学生', team_leader: '班主任', admin: '管理员', employee: '顾问', manager: '部门经理' }
export const leaveTypes = { personal: '事假', sick: '病假', emergency: '紧急请假' }
export const states = {
  pending: '待审批', approved: '已通过', rejected: '已驳回', returned: '已销假', cancelled: '已撤销',
  processing: '处理中', resolved: '已解决', closed: '已结案',
  success: '成功', failed: '失败', retrying: '重试中', mismatch: '有差异', matched: '已匹配', unreconciled: '待对账',
  healthy: '正常', unhealthy: '异常', unknown: '未检测',
}
export const badge = (state, text) => `<span class="badge ${esc(state)}">${esc(text || states[state] || state)}</span>`
export const action = (name, text, style = 'primary', data = '') =>
  `<button type="button" class="${style}" data-action="${name}" ${data}>${text}</button>`
export const empty = (text, glyph = 'file') => `<div class="empty">${icon(glyph, 35)}${esc(text)}</div>`
export const safeLink = url => /^https?:\/\//i.test(url)
  ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>`
  : esc(url)
export const tabs = (items, current, name) => `<div class="tabs">${Object.entries(items).map(([k, v]) =>
  action(name, esc(v), k === current ? 'active' : '', `data-value="${k}" aria-pressed="${k === current}"`)
).join('')}</div>`
export const field = (label, body) => `<label class="field"><span>${label}</span>${body}</label>`
export const input = (name, attrs = '') => `<input name="${name}" ${attrs}>`
export const area = (name, placeholder, attrs = '') =>
  `<textarea name="${name}" placeholder="${placeholder}" rows="4" ${attrs}></textarea>`
export const options = (values, current = '') => Object.entries(values).map(([k, v]) =>
  `<option value="${esc(k)}" ${current === k ? 'selected' : ''}>${esc(v)}</option>`).join('')
export const form = (name, body, submit, id = '') => `<form data-form="${name}" data-id="${id}">
  ${body}<footer>${action('close', '取消', 'outline')}<button class="primary">${submit}</button></footer></form>`
export const info = rows => `<dl>${rows.filter(([,v]) => v || v === 0).map(([k,v]) =>
  `<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>`
