import { qimeiHub } from './qimei-hub.js'
import { api } from './api.js'
import { start } from './auth.js'
import { resetSession, sessionSignal } from './storage.js'
import { el } from './ui.js'
import { today, assistant, manage, leads, org, integration } from './modules.js'

const icons = {
  lifecycle: 'M4 3h16v18H4zM8 3v18M11 8h6m-6 4h6',
  today: 'M3 5h18v16H3zM7 3v4m10-4v4M3 10h18M7 14h3m4 0h3M7 17h3',
  assistant: 'M4 4h16q2 0 2 2v10q0 2-2 2H9l-6 4v-4q-1 0-1-2V6q0-2 2-2ZM7 9h10M7 13h6',
  manage: 'M2 9l10-5 10 5-10 5zM6 11v6q6 4 12 0v-6M22 9v7',
  leads: 'M3 5h18v15H3zM14 10h4m-4 4h3M6 16q3-5 6 0M11 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
  org: 'M9 3h6v5H9zM12 8v4M5 16v-4h14v4M2 16h6v5H2zM16 16h6v5h-6z',
  integration: 'M4 8h16l-5-5M20 16H4l5 5'
}

function navLink(key, label, active, action) {
  const link = el('a', '', label)
  link.href = '#' + key
  if (action) link.dataset.action = action
  if (active) link.setAttribute('aria-current', 'page')
  if (icons[key]) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
    svg.setAttribute('viewBox', '0 0 24 24')
    svg.setAttribute('aria-hidden', 'true')
    const path = document.createElementNS(svg.namespaceURI, 'path')
    path.setAttribute('d', icons[key])
    svg.append(path)
    link.prepend(svg)
  }
  return link
}

function enter(profile) {
  const session = sessionSignal()
  const can = action => profile.capabilities.includes(action)
  const has = code => profile.visible_modules.includes(code)
  const pages = [
    ['today', '今日待办与消息', today],
    can('assistant.chat') && ['assistant', '企业助手', assistant, 'assistant.chat'],
    has('manage') && ['manage', '学生综管', manage],
    has('manage') && ['employee','team_leader','manager','admin'].includes(profile.role_code) &&
      ['lifecycle','留学档案',qimeiHub],
    has('M1') && ['leads', '客户研判', leads],
    has('M5') && ['org', '组织与报告', org],
    can('integration.manage') && ['integration', '集成与对账', integration, 'integration.manage']
  ].filter(Boolean)
  const tabs = [
    can('leave.view') && ['leave', can('leave.approve') ? '请假审批' : '请假记录', 'leave.view'],
    can('feedback.view') && ['feedback', '工单跟进', 'feedback.view'],
    can('score.view') && ['scores', '成绩管理', 'score.view'],
    ['enroll', '签约与发码']
  ].filter(Boolean)
  const chat = { turns: [], conversation: null }
  const main = document.querySelector('main')
  let current

  function route() {
    current?.abort()
    current = new AbortController()
    const signal = AbortSignal.any([session, current.signal])
    const [key, requested, ...extra] = location.hash.slice(1).split('/')
    const match = pages.find(([id]) => id === key)
    const valid = match && !extra.length && (requested === undefined ||
      (key === 'manage' && tabs.some(([id]) => id === requested)))
    const [page, label, render] = valid ? match : pages[0]
    if (!valid) history.replaceState(null, '', '#' + page)
    const tab = page === 'manage' ? requested || tabs[0][0] : null
    const nav = el('nav', 'menu')
    nav.setAttribute('aria-label', '工作台')
    for (const [id, title, , action] of pages) nav.append(navLink(id, title, id === page, action))
    const heading = el('h1', '', label)
    heading.tabIndex = -1
    const date = new Date().toLocaleDateString('zh-CN', { dateStyle: 'full', timeZone: 'Asia/Shanghai' })
    const panel = el('section', 'panel', el('div', 'spread heading', heading, el('span', 'muted', date)))
    if (tab) {
      const bar = el('nav', 'tabs')
      bar.setAttribute('aria-label', '学生综管')
      for (const [id, title, action] of tabs) bar.append(navLink('manage/' + id, title, id === tab, action))
      panel.append(bar)
    }
    const root = el('div', 'stack')
    panel.append(root)
    main.replaceChildren(el('div', 'desk', nav, panel))
    document.title = label + ' · 镁学工作台'
    heading.focus({ preventScroll: true })
    window.scrollTo(0, 0)
    async function request(path, options) {
      try {
        return await api(path, { ...options, signal })
      } catch (error) {
        if (!signal.aborted && error.status === 401) {
          resetSession()
          document.querySelector('#account').replaceChildren()
          main.replaceChildren('登录已失效，请重新登录。')
          location.reload()
        }
        throw error
      }
    }
    render(root, { api: request, can, tab, signal, chat, role: profile.role_code, userId: profile.user_id,
      allowsTab: id => has('manage') && tabs.some(([name]) => name === id) })
  }

  window.addEventListener('hashchange', route, { signal: session })
  route()
}

window.addEventListener('pageshow', event => {
  if (event.persisted) location.reload()
})
start(enter)
