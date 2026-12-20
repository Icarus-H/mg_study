import Mascot from './mascot-adapter.js'
import { confirmation } from './confirmation.js'
import { api } from './api.js'
import { clearChat, customerTurn, readChat, saveChat, readLocal, saveLocal, safeText } from './storage.js'

const careRules = [
  { hash: '#projects', text: '想比较两个项目？告诉我你的目标和预算。' },
  { hash: '#events', text: '想听哪一场讲座？我可以帮你找场次。' },
  { hash: '#faq', text: '还有没找到答案的问题吗？' },
  { hash: '#student', text: '想查成绩或了解请假流程？可以问我。' },
  { hash: '', text: '想从哪里开始？和我聊聊你的留学计划。' }
]

const publicActions = [
  ['general_chat', '聊天', '聊聊你的留学计划'],
  ['event_signup', '活动报名', '查讲座场次与余位', '我要报名活动'],
  ['contact_advisor', '联系顾问', '问问怎样预约咨询', '怎样联系留学顾问？'],
  ['business_query', '业务/学籍查询', '了解签约与学籍激活', '如何查询签约和学籍状态？'],
  ['faq', '常见问题', '了解申请与报名流程', '留学申请有哪些常见问题？'],
  ['course_recommend', '项目与课程推荐', '按目标挑选课程', '可以为我推荐留学项目与课程吗？']
]
const studentActions = [
  ['general_chat', '自由咨询', '问问校园服务'],
  ['leave', '请假办理', '申请请假或查看记录'],
  ['feedback', '反馈与投诉', '提交反馈或查看回复'],
  ['scores', '我的成绩', '查看课程成绩与学分'],
  ['academic', '学业截止日', '核对近期重要日期'],
  ['progress', '申请进度', '查看各校申请阶段']
]

// 旧报名卡只允许继续报名入口，项目、FAQ 等咨询入口应直接透传新问题。
export function carriesEventSignupDraft(entryIntent, pendingAction) {
  return Boolean(
    pendingAction?.action_type === 'event_register' &&
    (!entryIntent || entryIntent === 'event_signup')
  )
}

export function resolvePendingAction(role, entryIntent, pendingAction) {
  if (role === 'student') return pendingAction
  return carriesEventSignupDraft(entryIntent, pendingAction) ? pendingAction : undefined
}

function actionsFor({ role, profile, canEnter }) {
  if (role !== 'student') return publicActions
  return studentActions.filter(([intent]) => {
    if (intent === 'general_chat') return true
    if (!canEnter) return false
    const modules = profile?.visible_modules || []
    if (intent === 'academic' || intent === 'progress') return modules.includes('M4')
    const capability = intent === 'scores' ? 'score.view' : intent + '.view'
    return modules.includes(intent) && profile.capabilities?.includes(capability)
  })
}

const icons = {
  general_chat: 'M21 11a9 8 0 0 1-12 7.5L3 21l1.7-5A9 8 0 1 1 21 11ZM8 10h8m-8 4h5',
  business_query: 'M3 5h18v14H3zM14 10h4m-4 4h3M6 15q2-4 5 0M10.5 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0',
  faq: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM9 9a3 3 0 1 1 5 2.3Q12 12 12 14m0 3h.01',
  leave: 'M13 4H4v17h15v-9M9 15l1-4 9-9 3 3-9 9zM17 4l3 3',
  feedback: 'M2 5h20v14H2zM2 6l10 8L22 6',
  scores: 'M6 3h12v18H6zM9 8h6m-6 4h6m-6 4h3',
  progress: 'M4 19h16M6 14V9m6 5V6m6 8V3'
}

function badge(item, [intent, label, hint]) {
  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('aria-hidden', 'true')
  const symbol = { event_signup: '#calendar', academic: '#calendar', contact_advisor: '#advisor', course_recommend: '#cap' }[intent]
  const shape = document.createElementNS(ns, symbol ? 'use' : 'path')
  shape.setAttribute(symbol ? 'href' : 'd', symbol || icons[intent])
  svg.append(shape)
  item.append(svg)
  item.setAttribute('aria-label', label)
  const note = element(item.parentElement, 'span', 'owl-note')
  note.setAttribute('aria-hidden', 'true')
  item.setAttribute('aria-description', hint)
  element(note, 'strong', '', label)
  element(note, 'span', '', hint)
}

function element(parent, tag, className, text = '') {
  const el = document.createElement(tag)
  el.className = className
  el.textContent = text
  parent.append(el)
  return el
}

function button(parent, label, click, className = '') {
  const el = element(parent, 'button', className, label)
  el.type = 'button'
  el.onclick = click
  return el
}

function typeText(el, value, signal, onChange) {
  const chars = Array.from(value)
  const duration = matchMedia('(prefers-reduced-motion: reduce)').matches
    ? 0 : Math.min(1600, chars.length * 32)
  const start = performance.now()
  return new Promise(resolve => {
    function frame(now) {
      if (signal.aborted || !el.isConnected) return resolve()
      const percent = duration ? Math.min(1, (now - start) / duration) : 1
      el.textContent = chars.slice(0, Math.ceil(percent * chars.length)).join('')
      onChange?.()
      if (percent < 1) requestAnimationFrame(frame)
      else resolve()
    }
    frame(start)
  })
}

// Never let a server-supplied action determine a URL or submit a form.
function cardAction(card, session, actions, navigate, prompt) {
  const student = session.role === 'student'
  if (card.type === 'prompt') {
    const text = safeText(card.query || card.prompt || card.label).trim()
    if (text) return () => prompt(text)
  }
  if (typeof card.target !== 'string') return
  const target = card.target.replace(/^\/portal\//, '')
  if (card.type === 'navigate') {
    const allowed = ['#events', '#projects', '#faq', '#account']
    if (student) {
      if (session.canEnter) allowed.push('#student', ...actions.slice(1).map(([intent]) => '#student/' + intent))
    } else allowed.push('#account/activate')
    if (allowed.includes(target)) return () => navigate(target)
  }
  if (card.type === 'prefill') {
    const data = card.fields || card.prefill || card.payload || {}
    if (target === '#events' || target === 'event_signup') {
      return () => navigate('#events', { event_id: Number(data.event_id), remark: safeText(data.remark || '') })
    }
    if (!student && (target === '#account/activate' || target === 'activate')) {
      return () => navigate('#account/activate', { student_no: safeText(data.student_no || '') })
    }
  }
}

function createDrawer(root, actions, session, { navigate, expire }) {
  const { role, token, signal } = session
  const student = role === 'student'
  const dialog = element(root, 'dialog', 'chat-drawer')
  dialog.id = 'chat-drawer'
  dialog.setAttribute('aria-labelledby', 'chat-title')
  const head = element(dialog, 'div', 'chat-head')
  const icon = new Mascot()
  icon.mount(head)
  const title = element(head, 'div', 'chat-title')
  element(title, 'h2', '', '镁学助手').id = 'chat-title'
  element(title, 'p', '', student ? '学生服务 · 服务端记忆' : '留学咨询 · 本机暂存 24h / 最近 10 轮')
  if (!student) button(head, '新对话', newChat, 'chat-new')
  const close = button(head, '关闭', () => dialog.close(), 'chat-close')
  close.setAttribute('aria-label', '关闭聊天')
  const list = element(dialog, 'div', 'chat-list')
  list.setAttribute('role', 'log')
  list.setAttribute('aria-label', '历史记录')
  list.tabIndex = 0
  const welcome = student
    ? '你好，今天想了解哪项学生服务？'
    : '你好，我是镁学助手。告诉我你的升学目标，或从下方功能清单开始。'
  const tools = element(dialog, 'details', 'chat-tools')
  element(tools, 'summary', '', '功能清单')
  const choices = element(tools, 'div', 'chat-options')
  const form = element(dialog, 'form', 'chat-form')
  const input = element(form, 'textarea', '')
  input.id = 'chat-input'
  input.rows = 2
  input.placeholder = '输入你的问题…'
  input.setAttribute('aria-label', '咨询问题')
  input.maxLength = 4000
  input.required = true
  input.autocomplete = 'off'
  const send = element(form, 'button', 'primary', '发送')
  element(dialog, 'p', 'chat-note', '仅在报名时提供联系方式。请勿发送密码或绑定码。')
  const userId = session.profile?.user_id
  let chat = readChat(role, userId)
  function renderHistory() {
    list.replaceChildren()
    element(list, 'p', 'chat-reply', welcome)
    for (const { query, answer } of chat.history) {
      element(list, 'p', 'chat-question', safeText(query))
      element(list, 'p', 'chat-reply', safeText(answer))
    }
    showConfirmation()
    scrollEnd()
  }
  let nextIntent
  let busy = false
  let conversation = new AbortController()
  function showConfirmation() {
    list.querySelector('.chat-confirm')?.remove()
    const controls = confirmation(chat.pending_action, text => ask(text))
    if (controls) list.append(controls)
  }
  renderHistory()
  function resetChat() {
    conversation.abort()
    conversation = new AbortController()
    icon.stopTalk()
    busy = send.disabled = false
    nextIntent = undefined
    input.value = ''
    chat = { history: [] }
    renderHistory()
  }
  function newChat() {
    if (chat.pending_action) {
      api('/api/junqin/portal/chat', { token, body: { query: '取消', pending_action: chat.pending_action } }).catch(() => {})
    }
    clearChat(role)
    resetChat()
    element(list, 'p', 'chat-source', '已开始新对话。')
    open()
  }
  if (!student) {
    window.addEventListener('storage', event => {
      if (event.key !== 'portal:chat:' + role) return
      if (!event.newValue) return resetChat()
      if (!busy) {
        chat = readChat(role, userId)
        renderHistory()
      }
    }, { signal })
  }
  function scrollEnd() {
    list.scrollTop = list.scrollHeight
  }
  function open(intent) {
    if (!student && !busy && (chat.history.length || chat.pending_action)) {
      const saved = readChat(role, userId)
      if (!saved.history.length && !saved.pending_action) resetChat()
    }
    tools.open = false
    nextIntent = intent
    if (!dialog.open) dialog.showModal()
    input.focus()
    scrollEnd()
  }
  function go(hash, fields) {
    dialog.close()
    navigate(hash, fields)
  }
  function displayCards(cards) {
    const links = document.createElement('div')
    links.className = 'chat-cards'
    for (const card of cards) {
      const label = safeText(card.label || '')
      const action = cardAction(card, session, actions, go, ask)
      if (label && action) button(links, label, action)
    }
    if (links.childElementCount) list.append(links)
  }
  async function ask(value, intent) {
    open(intent)
    const raw = (value || '').trim().slice(0, 4000)
    const query = safeText(raw)
    if (!query || busy) {
      if (query) input.value = query
      return
    }
    nextIntent = undefined
    busy = send.disabled = true
    input.value = ''
    element(list, 'p', 'chat-question', query)
    const reply = element(list, 'p', 'chat-reply', '正在思考…')
    scrollEnd()
    icon.setMood('thinking')
    list.querySelector('.chat-confirm')?.remove()
    if (!student && intent && intent !== 'event_signup' && chat.pending_action?.action_type === 'event_register') {
      delete chat.pending_action
      saveChat(role, chat, userId)
    }
    const pendingAction = resolvePendingAction(role, intent, chat.pending_action)
    const signup = !student && (pendingAction || intent === 'event_signup' ||
      (!intent && /报名|预约讲座|参加.*活动/.test(raw)))
    const body = { query: signup && !query.includes('隐私的信息已隐藏') ? raw : query,
      entry_intent: intent, pending_action: pendingAction }
    if (student && chat.conversation_id) body.conversation_id = chat.conversation_id
    if (!student) body.client_history = chat.history.slice(-10).map(({ query, answer }) => ({
      query: safeText(query).slice(0, 160), answer: safeText(answer).slice(0, 160)
    }))
    const active = AbortSignal.any([signal, conversation.signal])
    try {
      const data = await api('/api/junqin/portal/chat', { body, token, signal: active })
      if (active.aborted) return
      const answer = safeText(data.answer || '').trim()
      if (!answer || data.memory_mode !== (student ? 'server' : 'browser')) throw new Error()
      if (student) chat.conversation_id = data.conversation_id || ''
      else chat.history = [...chat.history, customerTurn(query, answer, signup || data.pending_action)].slice(-10)
      if (answer.includes('报名预览已失效') || !data.pending_action) delete chat.pending_action
      else chat.pending_action = data.pending_action
      saveChat(role, chat, userId)
      icon.startTalk()
      await typeText(reply, answer, active, scrollEnd)
      if (active.aborted) return
      const source = safeText(data.source || '')
      const label = source === 'local_rule' ? '本地规则回复' : '回答来源'
      element(list, 'p', 'chat-source', label + ' · ' + source)
      if (data.cards?.some(card => card.target === '/portal/#events')) {
        element(list, 'p', 'chat-source', '场次、时间和名额以站内活动页为准。')
      }
      if (!chat.pending_action) displayCards(data.cards || [])
    } catch (error) {
      if (active.aborted) return
      if (error.status === 401) return expire()
      if (error.status === 409 && chat.pending_action) {
        delete chat.pending_action
        saveChat(role, chat, userId)
      }
      reply.textContent = error.status === 409 ? '预览已失效，请重新办理。' : '暂时未能获取回答，请核实办理结果。'
      if (!input.value) {
        input.value = query
        nextIntent = intent
      }
    } finally {
      if (!active.aborted) {
        showConfirmation()
        icon.stopTalk()
        busy = send.disabled = false
        scrollEnd()
      }
    }
  }
  input.onkeydown = event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault()
      if (!busy) form.requestSubmit()
    }
  }
  form.onsubmit = event => {
    event.preventDefault()
    if (input.value.trim() && !busy) ask(input.value, nextIntent)
  }
  function choose([intent, , , query]) {
    if (student && ['academic', 'progress'].includes(intent)) return go('#student/' + intent)
    ask(query || { leave: '我要请假', feedback: '我要反馈', scores: '我的成绩' }[intent], intent)
  }
  for (const action of actions) {
    button(choices, action[1], () => choose(action)).dataset.intent = action[0]
  }
  return { ask, choose, destroy: () => { dialog.close(); icon.destroy() } }
}

function ringLayout(body, size, count) {
  const { clientWidth, clientHeight } = document.documentElement
  const cx = body.left + body.width / 2
  const cy = body.top + body.height / 2
  const radius = Math.round((body.width + size) / 2 + (clientWidth <= 640 ? 10 : 13))
  const pad = 10 + size / 2
  const turn = 2 * Math.PI
  const point = (r, angle) => ({ x: cx + r * Math.sin(angle), y: cy - r * Math.cos(angle) })
  const safe = ({ x, y }) => x >= pad && x <= clientWidth - pad && y >= pad && y <= clientHeight - pad
  const ring = Array.from({ length: count }, (_, i) => point(radius, turn * i / count))
  if (ring.every(safe)) return { points: ring, radius, outer: radius, full: true }

  // 从不可用点开始绕一周，跨越十二点的弧段也能连续计数。
  function arc(r, remaining) {
    const step = turn / 360
    const samples = Array.from({ length: 360 }, (_, i) => safe(point(r, i * step)))
    const origin = samples.indexOf(false)
    let length = 0, longest = 0, end = 0
    for (let i = origin + 1; i <= origin + samples.length; i++) {
      length = samples[i % samples.length] ? length + 1 : 0
      if (length > longest) {
        longest = length
        end = i
      }
    }
    if (!longest) return []
    // 用弦长约束中心距，近整圈时也要给首尾留出间隔。
    const gap = 2 * Math.asin((size + 6) / (2 * r))
    const span = Math.min((longest - 1) * step, turn - gap)
    const n = Math.min(remaining, 1 + Math.floor(span / gap))
    return Array.from({ length: n }, (_, i) =>
      point(r, end * step - span + (n === 1 ? span / 2 : i * span / (n - 1))))
  }
  const points = arc(radius, count)
  let outer = radius
  if (points.length < count) {
    outer += size + 8
    points.push(...arc(outer, count - points.length))
  }
  return { points, radius, outer, full: false }
}

function createDock(root, actions, { signal, role }, drawer) {
  const dock = element(root, 'div', 'owl-dock')
  const owl = button(dock, '', null, 'owl-trigger')
  owl.id = 'owl'
  owl.setAttribute('aria-label', '镁学助手，展开快捷菜单')
  owl.setAttribute('aria-controls', 'owl-menu')
  owl.setAttribute('aria-expanded', 'false')
  const mascot = new Mascot()
  mascot.mount(owl)
  const menu = element(dock, 'div', 'owl-menu')
  menu.id = 'owl-menu'
  menu.inert = true
  menu.setAttribute('role', 'group')
  menu.setAttribute('aria-label', '快捷菜单')
  const greeting = element(dock, 'div', 'owl-greeting')
  greeting.hidden = true
  const bubble = button(greeting, '', () => ask(), 'owl-care')
  const dismiss = button(greeting, '×', () => {
    hideCare()
    owl.focus({ preventScroll: true })
  }, 'owl-dismiss')
  dismiss.setAttribute('aria-label', '关闭问候')
  let drag
  let moved = false
  let pokeTimer, careTimer, hideTimer
  const saved = readLocal('owl')
  let position = Number.isFinite(saved?.left) && Number.isFinite(saved?.top) ? saved : null
  const clamp = (value, limit) => Math.max(10, Math.min(value, limit - 10))

  function place(left, top) {
    const { clientWidth, clientHeight } = document.documentElement
    const width = clientWidth - owl.offsetWidth
    const height = clientHeight - owl.offsetHeight
    left = clamp(left ?? width - (clientWidth <= 640 ? 56 : 74), width)
    top = clamp(top ?? height - (clientWidth <= 640 ? 70 : 74), height)
    dock.style.left = left + 'px'
    dock.style.top = top + 'px'
    dock.dataset.side = left < width / 2 ? 'left' : 'right'
    dock.dataset.direction = top < height / 2 ? 'down' : 'up'
    return { left, top }
  }

  function fitGreeting() {
    if (greeting.hidden) return
    const anchor = dock.getBoundingClientRect()
    const { clientWidth, clientHeight } = document.documentElement
    const right = dock.dataset.side === 'left'
    const down = dock.dataset.direction === 'down'
    const maxX = clientWidth - greeting.offsetWidth
    const maxY = clientHeight - greeting.offsetHeight
    let x = right ? anchor.right + 10 : anchor.left - 10 - greeting.offsetWidth
    let y = anchor.top + (anchor.height - greeting.offsetHeight) / 2
    if (x < 10 || x > maxX - 10) {
      x = right ? anchor.left : anchor.right - greeting.offsetWidth
      const below = anchor.bottom + 9
      const above = anchor.top - greeting.offsetHeight - 9
      y = above < 10 || (down && below <= maxY - 10) ? below : above
    }
    greeting.style.left = clamp(x, maxX) - anchor.left + 'px'
    greeting.style.top = clamp(y, maxY) - anchor.top + 'px'
  }

  function fitNote(note, body, x, y, half, points) {
    const { clientWidth, clientHeight } = document.documentElement
    const dx = x - body.left - body.width / 2
    const dy = y - body.top - body.height / 2
    const leftRoom = x - half - 20
    const rightRoom = clientWidth - x - half - 20
    let right = Math.abs(dx) <= 10 ? rightRoom > leftRoom : dx > 0
    if ((right ? rightRoom : leftRoom) < 140) right = rightRoom > leftRoom
    note.dataset.align = right ? 'right' : 'left'
    note.style.maxWidth = Math.min(210, right ? rightRoom : leftRoom) + 'px'
    const w = note.offsetWidth, h = note.offsetHeight
    let left = clamp(right ? x + half + 10 : x - half - 10 - w, clientWidth - w)
    let top = clamp(y - h / 2, clientHeight - h)
    // 靠边翻转时尽量把说明放到整组按钮之外，保留其余入口。
    const overlaps = points.some(p => Math.abs(p.x - left - w / 2) < half + w / 2 &&
      Math.abs(p.y - top - h / 2) < half + h / 2)
    if (overlaps) {
      const edge = right ? Math.max(...points.map(p => p.x)) : Math.min(...points.map(p => p.x))
      const outside = right ? edge + half + 10 : edge - half - 10 - w
      if (outside >= 10 && outside + w <= clientWidth - 10) left = outside
    }
    if (left < body.right + 6 && left + w > body.left - 6 &&
        top < body.bottom + 6 && top + h > body.top - 6) {
      const above = body.top - h - 6
      const below = body.bottom + 6
      top = above >= 10 && (dy < 0 || below + h > clientHeight - 10) ? above : below
    }
    note.style.left = left - x + half + 'px'
    note.style.top = clamp(top, clientHeight - h) - y + half + 'px'
  }

  function fitMenu() {
    const body = owl.getBoundingClientRect()
    const dockRect = dock.getBoundingClientRect()
    const size = menu.firstElementChild.offsetWidth
    const { points, radius, outer, full } = ringLayout(body, size, menu.childElementCount)
    menu.classList.toggle('full', full)
    menu.style.setProperty('--ring-r', radius + 'px')
    menu.style.setProperty('--outer-r', outer + 'px')
    points.forEach(({ x, y }, index) => {
      const slot = menu.children[index]
      slot.style.left = x - dockRect.left + 'px'
      slot.style.top = y - dockRect.top + 'px'
      slot.style.setProperty('--from-x', body.left + body.width / 2 - x + 'px')
      slot.style.setProperty('--from-y', body.top + body.height / 2 - y + 'px')
      fitNote(slot.querySelector('.owl-note'), body, x, y, size / 2, points)
    })
  }
  function resize() {
    if (document.querySelector('.butler')) return
    const point = place(position?.left, position?.top)
    if (position) {
      position = point
      saveLocal('owl', position)
    }
    fitMenu()
    fitGreeting()
  }

  function hideCare() {
    clearTimeout(hideTimer)
    if (!greeting.hidden) {
      greeting.hidden = true
      mascot.stopTalk()
    }
  }
  function scheduleHide() {
    clearTimeout(hideTimer)
    hideTimer = setTimeout(hideCare, 8000)
  }
  const cooldown = 5 * 60 * 1000
  async function offerCare() {
    const wait = Number(readLocal('careAt') || 0) + cooldown - Date.now()
    if (wait > 0 || document.hidden || document.querySelector('dialog[open]') || drag || !menu.inert) {
      careTimer = setTimeout(offerCare, Math.max(wait, 15000))
      return
    }
    const rule = careRules.find(item => item.hash && location.hash === item.hash)
    const gesture = matchMedia('(hover: hover)').matches ? '悬停' : '轻触'
    const welcome = role === 'student'
      ? '欢迎回来！点我聊聊，或打开菜单查看学生服务。'
      : '欢迎来到镁学！点我聊聊，或' + gesture + '猫头鹰找项目、查活动。'
    saveLocal('careAt', Date.now())
    greeting.hidden = false
    mascot.startTalk()
    await typeText(bubble, rule?.text || welcome, signal, fitGreeting)
    if (signal.aborted) return
    if (!greeting.hidden) {
      mascot.stopTalk()
      if (!greeting.matches(':hover, :focus-within')) scheduleHide()
    }
    careTimer = setTimeout(offerCare, cooldown)
  }
  careTimer = setTimeout(offerCare, 950)
  function pauseGreeting() { clearTimeout(hideTimer) }
  function resumeGreeting() {
    if (!greeting.matches(':hover, :focus-within')) scheduleHide()
  }
  greeting.addEventListener('pointerenter', pauseGreeting)
  greeting.addEventListener('pointerleave', resumeGreeting)
  greeting.addEventListener('focusin', pauseGreeting)
  greeting.addEventListener('focusout', resumeGreeting)

  function expand(show) {
    if (show) hideCare()
    menu.inert = !show
    owl.setAttribute('aria-expanded', String(show))
  }
  function closeMenu() {
    if (menu.contains(document.activeElement) || greeting.contains(document.activeElement)) owl.focus({ preventScroll: true })
    hideCare()
    expand(false)
  }
  function ask(query, intent) {
    closeMenu()
    return drawer.ask(query, intent)
  }
  for (const [index, action] of actions.entries()) {
    const slot = element(menu, 'div', 'owl-slot')
    slot.style.setProperty('--delay', index * 42 + 'ms')
    const item = button(slot, '', () => {
      closeMenu()
      drawer.choose(action)
    })
    item.dataset.intent = action[0]
    badge(item, action)
  }
  resize()
  window.addEventListener('resize', resize, { signal })
  // 管家只在底栏停靠。退出后按当前视口恢复用户原有雪鸮位置和环形菜单。
  const observer = new ResizeObserver(resize)
  observer.observe(owl)
  signal.addEventListener('abort', () => observer.disconnect(), { once: true })
  function react(mood) {
    clearTimeout(pokeTimer)
    mascot.setMood(mood)
    pokeTimer = setTimeout(() => mascot.stopTalk(), 960)
  }
  owl.onpointerenter = event => {
    if (event.pointerType === 'mouse' && !drag) {
      expand(true)
      react('shy')
    }
  }
  dock.onpointerleave = event => {
    if (event.pointerType === 'mouse' && !menu.contains(document.activeElement)) expand(false)
  }
  dock.onfocusout = event => {
    if (!dock.contains(event.relatedTarget)) expand(false)
  }
  dock.onkeydown = event => {
    if (event.key === 'Escape') {
      closeMenu()
      owl.focus()
    }
  }
  document.addEventListener('pointerdown', event => {
    if (!dock.contains(event.target)) expand(false)
  }, { signal })
  owl.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0) return
    // Suppress native link/image dragging when crossing the masthead.
    event.preventDefault()
    moved = false
    if (document.querySelector('.butler')) return
    const { left, top } = dock.getBoundingClientRect()
    drag = { x: event.clientX, y: event.clientY, left, top }
    owl.setPointerCapture(event.pointerId)
  }
  owl.onpointermove = event => {
    if (!drag || !event.isPrimary) return
    const dx = event.clientX - drag.x
    const dy = event.clientY - drag.y
    if (!moved && Math.hypot(dx, dy) < 7) return
    if (!moved) {
      moved = true
      expand(false)
      hideCare()
      mascot.setMood('shy')
    }
    place(drag.left + dx, drag.top + dy)
  }
  owl.onpointerup = owl.onpointercancel = event => {
    if (!drag || !event.isPrimary) return
    if (moved) {
      position = event.type === 'pointercancel'
        ? dock.getBoundingClientRect()
        : { left: drag.left + event.clientX - drag.x, top: drag.top + event.clientY - drag.y }
      resize()
      mascot.stopTalk()
    }
    drag = null
  }
  owl.onclick = event => {
    if (moved && event.detail) return
    expand(event.pointerType === 'mouse' || menu.inert)
    react('happy')
  }
  function destroy() {
    clearTimeout(careTimer)
    clearTimeout(pokeTimer)
    clearTimeout(hideTimer)
    mascot.destroy()
  }
  return { ask, destroy }
}

export function createCompanion(handlers) {
  const root = document.querySelector('#companion')
  let dock, drawer
  return {
    mount(session) {
      const actions = actionsFor(session)
      drawer = createDrawer(root, actions, session, handlers)
      dock = createDock(root, actions, session, drawer)
    },
    ask(query, intent) {
      return dock?.ask(query, intent)
    },
    reset() {
      dock?.destroy()
      drawer?.destroy()
      root.replaceChildren()
      dock = drawer = null
    }
  }
}
