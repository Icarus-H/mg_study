import { confirmation } from './confirmation.js'
import { api } from './api.js'
import { createVoice, locales } from './voice.js'
import { labels } from './butler-labels.js'
import { display, element as el, renderCards, renderMarkdown } from './butler-content.js'

const paths = {
  menu: 'M3 5h18M3 12h13M3 19h18', close: 'M5 5l14 14M5 19 19 5',
  newChat: 'M12 4v16M4 12h16', search: 'M18 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6',
  memories: 'M6 3h12v18l-6-4-6 4z', settings: 'M4 7h4m4 0h8M4 17h9m4 0h3M8 4h4v6H8zm5 10h4v6h-4z',
  mic: 'M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0ZM5 11a7 7 0 1 0 14 0M12 18v4M9 22h6',
  send: 'M12 20V4m-7 7 7-7 7 7', latest: 'M12 4v16m-7-7 7 7 7-7',
  care: 'M12 20 4 12C-2 5 7 0 12 7 17 0 26 5 20 12Z',
  schedule: 'M3 5h18v16H3zm4-2v4m10-4v4M3 10h18m-13 5 3 3 5-5',
  life: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM2 12h20M12 2q-9 10 0 20 9-10 0-20',
  progress: 'M2 8l10-5 10 5-10 5zM6 10v7q6 5 12 0v-7m4-2v9',
  copy: 'M8 8h12v13H8zM4 16V3h11', like: 'M3 10h4v11H3zm4 1 5-9q4 0 2 7h5q3 0 2 4l-2 7H7'
}
function icon(key) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('aria-hidden', 'true')
  const path = document.createElementNS(svg.namespaceURI, key === 'book' ? 'use' : 'path')
  if (key === 'book') path.setAttribute('href', '#book')
  else path.setAttribute('d', paths[key === 'dislike' ? 'like' : key])
  if (key === 'dislike') path.setAttribute('transform', 'rotate(180 12 12)')
  svg.append(path)
  return svg
}

export function timeGroup(row, now = new Date()) {
  const stamp = row.update_time || row.updated_at || row.create_time
  const date = new Date(String(stamp).replace(' ', 'T'))
  // 比较本地日历日，避免夏令时影响昨天的判断。
  const day = d => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())
  const age = (day(now) - day(date)) / 86400000
  return age <= 0 ? 'today' : age === 1 ? 'yesterday' : age < 7 ? 'week' : 'earlier'
}

const defaults = ['查询我的申请进度', '帮我看看最近的学业节点', '最近压力很大，整夜睡不着']
const topics = [/压力|睡|心情/, /学业|截止|考试|提醒|成绩/, /医疗|海外|交通|租房/, /进度|材料/]
const topic = text => topics.findIndex(regex => regex.test(text))
export function questions(ui, popular = [], code = 'zh') {
  const items = [...new Set((ui?.suggestions || []).map(display).filter(Boolean))]
  const hot = popular.map(display).filter(Boolean)
  // 齐镁各语言模板的四个主题顺序相同，热门问题只有中文。
  const rank = text => {
    const id = code === 'zh' ? topic(text) : items.indexOf(text)
    const i = hot.findIndex(q => q === text || (id >= 0 && topic(q) === id))
    return i < 0 ? Infinity : i
  }
  const ordered = [...items].sort((a, b) => rank(a) - rank(b))
  const t = labels(code)
  const fallback = code === 'zh' ? [...hot, ...defaults] : [t.progress, t.academic, t.life]
  return [...new Set([...ordered, ...fallback])].slice(0, 3)
}

export function needsReplacement(draft, question) {
  return !!draft.trim() && draft !== question
}

const validId = n => Number.isSafeInteger(n) && n > 0
const busyVoice = state => ['requesting', 'listening', 'recognizing'].includes(state)

const transactions = '/api/junqin/portal/chat'
const specialized = '/api/qimei/chat/messages'
const naturalChat = '/api/junqin/portal/butler/chat'
const studentIntents = [
  /学业|截止|ddl|考试|考务|准考证|论文|答辩|提醒/i,
  /申请进度|进度|网申|文书|offer|录取|签证|材料审核/i,
  /心情|压力|焦虑|难过|难受|郁闷|失眠|睡不着|孤独|想家|情绪|崩溃|想哭|抑郁|心累|很累|好累|自伤|自杀|不想活|轻生/,
  /就医|医院|医保|看病|租房|地铁|公交|交通|使馆|领事|紧急电话|报警|急救|海外生活|同学社区|社区/,
  /转介绍|老带新|优惠码|增值|续费|转人工|找老师|联系班主任|联系顾问/,
  /几点|现在时间|汇率|换算|计算器|^\s*[\d.+\-*/()\s=]{3,}$|查.{0,4}天气|天气预报/,
  /(?:北京|上海|广州|深圳|香港|伦敦|柏林|慕尼黑|新加坡|东京|纽约|悉尼|多伦多|巴黎|首尔).{0,6}天气/
]

export function chatPath(content, state = {}) {
  const transaction = /请假|病假|事假|销假|请.{1,5}天假|工单|反馈|投诉|提交建议|成绩|查.{0,5}(?:分数|绩点)|我的绩点/
  if (state.pending || (content === '继续' && state.followups?.length) || transaction.test(content)) return transactions
  return studentIntents.some(intent => intent.test(content)) ? specialized : naturalChat
}

function isCare(message) {
  return [message, message?.data].some(item => item && (
    /psych|emotion|care|handover|emergency|crisis|high.risk/i.test(item.intent) ||
    item.notice || item.high_risk || item.is_high_risk || item.risk?.high_risk ||
    /high|critical|urgent|severe|高/i.test(item.risk?.level || item.risk_level || item.risk)
  ))
}

export function shouldFallbackToButler(data) {
  return !isCare(data) && /没有可核实的当期资料|暂时没有可核实的答案|请提供一个明确城市/.test(data?.reply)
}

export function butlerRequest(content, language, state) {
  const client_history = []
  const rows = state.rows.slice(-12)
  for (let i = 1; i < rows.length; i++) {
    const [question, response] = [rows[i - 1], rows[i]]
    if (question.role !== 'user' || response.role !== 'assistant' || response.privateCare || isCare(response)) continue
    client_history.push({ query: display(question.content).slice(0, 800), answer: display(response.reply).slice(0, 800) })
  }
  return { query: content, language, conversation_id: state.butlerConversation || '', client_history }
}

export function renderButler({ root, token, signal, back, expire, conversation: state, pages }) {
  let config = state.config || { language: 'zh', options: [], ui: { welcome: '你好！想从哪里开始？', placeholder: '想聊点什么？' } }
  let t = labels(config.language)
  let popular = [], sessions = [], historyStatus = 'loading'
  let sending = false, reading = false, switching = false, away = false
  let turns = 0, requests = 0
  const request = (path, options = {}) => api('/api/qimei/chat/' + path, {
    token, signal: AbortSignal.any([signal, AbortSignal.timeout(path === 'messages' ? 60000 : 12000)]), ...options
  })

  const part = name => el('div', 'bt-' + name)
  const app = el('div', 'butler')
  const side = el('aside', 'bt-side')
  const shade = part('shade'), main = part('main'), top = part('top')
  const stream = part('stream'), feed = part('feed'), welcome = part('welcome')
  const composer = part('composer'), chips = part('chips'), box = part('box')
  const input = el('textarea'), search = el('input'), recent = part('recent')
  const status = part('alert'), languageError = part('alert'), replace = part('alert'), speech = part('speech')
  const dialog = el('dialog', 'bt-dialog')
  for (const region of [status, languageError, replace, speech]) region.setAttribute('role', 'status')
  feed.setAttribute('role', 'log')
  search.type = 'search'
  input.maxLength = 2000
  input.rows = 2
  input.value = state.draft
  function label(key, tag = 'span') {
    const item = el(tag, '', t[key])
    item.dataset.label = key
    return item
  }
  function control(key, click, glyph, compact = false) {
    const button = el('button')
    button.type = 'button'
    button.onclick = click
    if (glyph) button.append(icon(glyph))
    if (compact) {
      button.dataset.hint = key
      button.title = t[key]
      button.setAttribute('aria-label', t[key])
    } else button.append(label(key))
    return button
  }
  const menu = control('menu', () => toggleSide(side.hidden), 'menu', true)
  const create = control('newChat', () => openSession(), 'newChat')
  const searchBox = part('search')
  searchBox.append(icon('search'), search)
  search.oninput = listHistory
  side.append(create, searchBox, recent, control('memories', showMemories, 'memories'),
    control('settings', settings, 'settings'))
  const mobile = matchMedia('(max-width: 760px)')
  let keyboardFocus = false
  function toggleSide(open) {
    if (!open && side.hidden) return
    if (open && mobile.matches) voice.stop()
    side.hidden = !open
    main.inert = open && mobile.matches
    shade.hidden = !main.inert
    menu.setAttribute('aria-expanded', String(open))
    if (open) {
      create.focus()
      loadSessions()
    } else if (keyboardFocus) menu.focus({ preventScroll: true })
  }
  mobile.addEventListener('change', () => toggleSide(false), { signal })
  shade.onclick = () => toggleSide(false)
  app.onpointerdown = () => { keyboardFocus = false }
  app.onkeydown = event => {
    keyboardFocus = true
    if (event.key === 'Escape' && !dialog.open && !side.hidden) toggleSide(false)
  }
  side.hidden = shade.hidden = true
  menu.setAttribute('aria-expanded', 'false')
  const picker = el('select')
  const overview = el('a', '', '← 返回总览')
  overview.href = '#student/overview'
  top.append(menu, icon('book'), label('brand', 'strong'), overview, picker, control('home', back))
  const latest = control('latest', bottom, 'latest')
  latest.className = 'bt-latest'
  latest.hidden = true
  stream.append(welcome, feed)
  const mic = control('mic', startVoice, 'mic', true)
  const submit = control('send', send, 'send', true)
  mic.className = 'bt-mic'
  submit.className = 'bt-send'
  box.append(input, speech, mic, submit)
  composer.append(latest, languageError, status, replace, chips, box, label('privacy', 'small'))
  main.append(top, stream, composer)
  app.append(side, shade, main, dialog)
  root.replaceChildren(app)
  const voice = createVoice({ language: config.language, signal, onChange: showSpeech })
  document.getElementById('companion')?.addEventListener('click', voice.stop, { signal })
  signal.addEventListener('abort', () => {
    state.draft = input.value
    if (dialog.open) dialog.close()
  }, { once: true })

  function updateInput() {
    input.style.height = 'auto'
    input.style.height = input.scrollHeight + 'px'
    input.readOnly = sending || reading || busyVoice(voice.state)
    submit.disabled = input.readOnly || switching || !input.value.trim() || input.value.length > input.maxLength
    mic.disabled = input.readOnly || switching
    for (const button of app.querySelectorAll('.bt-chips button, .bt-links button, .chat-confirm button')) button.disabled = input.readOnly
    create.disabled = sending
    for (const button of recent.querySelectorAll('button')) button.disabled = sending
  }
  input.oninput = () => {
    status.replaceChildren()
    speech.replaceChildren()
    updateInput()
  }
  input.onkeydown = event => {
    if (!event.isComposing && event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      send()
    }
  }
  async function resetTransaction() {
    if (state.pending) {
      try {
        await api('/api/junqin/portal/chat', { token, signal, body: { query: '取消', pending_action: state.pending } })
      } catch (error) {
        if (error.status !== 409) throw error
      }
      feed.querySelector('.chat-confirm')?.remove()
    }
    state.pending = state.conversation = state.followups = null
  }

  function fill(question, quick = false) {
    if (input.readOnly) return
    const apply = async () => {
      if (quick && state.pending) {
        sending = true
        updateInput()
        try { await resetTransaction() }
        catch { status.replaceChildren(label('failed')); return }
        finally { sending = false; updateInput() }
      }
      replace.replaceChildren()
      input.value = question
      input.oninput()
      input.focus()
    }
    if (!needsReplacement(input.value, question)) return apply()
    replace.replaceChildren(label('draft'), control('replace', apply), control('keep', () => {
      replace.replaceChildren()
      input.focus()
    }))
  }

  function startVoice() {
    if (voice.state === 'unsupported' || state.informed) return voice.start(input.value)
    speech.replaceChildren(label('disclosure'), control('start', () => {
      state.informed = true
      voice.start(input.value)
    }), control('cancel', () => speech.replaceChildren()))
  }
  function showSpeech(next, text) {
    if (signal.aborted) return
    if (text !== undefined) input.value = text
    speech.replaceChildren()
    if (next !== 'idle') speech.append(label(next === 'unsupported' && !window.isSecureContext ? 'insecure' : next))
    if (busyVoice(next)) {
      replace.replaceChildren()
      status.replaceChildren()
      if (next !== 'requesting') {
        const wave = part('wave')
        wave.append(el('i'), el('i'), el('i'), el('i'), el('i'))
        speech.prepend(wave)
      }
      speech.append(control('stop', voice.stop), control('cancel', voice.cancel))
    }
    if (input.value.length > input.maxLength) speech.append(el('span', '', input.value.length + ' / 2000'))
    updateInput()
  }

  function drawChips() {
    const qs = questions(config.ui, popular, config.language)
    chips.replaceChildren(...qs.map((q, i) => {
      const btn = el('button')
      const index = config.language === 'zh' ? topic(q) : config.ui.suggestions?.indexOf(q)
      btn.title = q
      btn.append(icon(['care', 'schedule', 'life', 'progress'][index] || ['progress', 'schedule', 'life'][i]), el('span', '', q))
      btn.onclick = () => fill(q, true)
      btn.disabled = input.readOnly
      return btn
    }))
    chips.scrollLeft = 0
  }
  function populate(select) {
    const options = config.options.filter(o => Object.hasOwn(locales, o.code))
    select.replaceChildren(...options.map(o => new Option(o.native, o.code)))
    if (!options.length) select.add(new Option('中文', 'zh'))
    select.value = config.language
    select.setAttribute('aria-label', config.ui.language_label || '语言')
    select.onchange = () => changeLanguage(select.value)
    select.disabled = switching || !options.length
  }
  function translate() {
    app.lang = locales[config.language]
    for (const item of app.querySelectorAll('[data-label]')) item.textContent = t[item.dataset.label]
    for (const item of app.querySelectorAll('[data-hint]')) {
      item.title = t[item.dataset.hint]
      item.setAttribute('aria-label', item.title)
    }
    populate(picker)
    search.placeholder = t.search
    search.setAttribute('aria-label', t.search)
    input.placeholder = config.ui.placeholder
    mic.title = t.mic + ' · ' + t.disclosure
    input.setAttribute('aria-label', config.ui.placeholder)
    const text = config.ui.welcome.replace(/[,、]?\s*\{name\}(さん|님)?/, '')
    // 保留服务端问候和收尾问句，长自我介绍用五个场景概括。
    const title = text.replace(/^(.+?[!！])[^!！]+[。.]\s*([^。.]+[?？])$/, config.language === 'zh' ? '$1$2' : '$1 $2')
    const campus = el('img')
    campus.src = './campus.svg'
    campus.alt = ''
    welcome.replaceChildren(campus, el('h1', '', title), label('intro', 'p'))
    drawChips()
    listHistory()
    updateInput()
  }
  async function changeLanguage(code) {
    if (switching) return
    switching = true
    voice.setLanguage(config.language)
    speech.replaceChildren()
    replace.replaceChildren()
    languageError.replaceChildren()
    for (const select of app.querySelectorAll('select')) select.disabled = true
    updateInput()
    try {
      const next = await request('language' + (code ? '?language=' + code : ''))
      if (!Object.hasOwn(locales, next.language) || !Array.isArray(next.options) ||
          !next.ui?.welcome || !next.ui.placeholder || !Array.isArray(next.ui.suggestions)) throw new Error()
      state.config = config = next
      t = labels(config.language)
      voice.setLanguage(config.language)
      speech.replaceChildren()
    } catch {
      languageError.replaceChildren(label('offline'), control('retry', () => changeLanguage(code)))
    } finally {
      switching = false
      if (!signal.aborted) {
        translate()
        if (dialog.open && dialog.querySelector('select')) settings()
      }
    }
  }

  function bottom() {
    stream.scrollTop = stream.scrollHeight
    latest.hidden = true
    away = false
  }
  stream.onscroll = () => {
    away = stream.scrollHeight - stream.clientHeight - stream.scrollTop > 100
    latest.hidden = !away
  }
  function follow() {
    if (!away) bottom()
    else latest.hidden = false
  }

  function listHistory() {
    recent.replaceChildren()
    if (historyStatus) {
      recent.append(label(historyStatus))
      if (historyStatus === 'error') recent.append(control('retry', loadSessions))
      return
    }
    const query = search.value.trim().toLowerCase()
    for (const group of ['today', 'yesterday', 'week', 'earlier']) {
      const rows = sessions.filter(s => timeGroup(s) === group &&
        [s.title, s.summary].some(value => display(value).toLowerCase().includes(query)))
      if (!rows.length) continue
      recent.append(label(group, 'small'))
      for (const row of rows) {
        const button = el('button', '', display(row.title || row.summary) || t.newChat)
        button.onclick = () => openSession(row.id)
        button.disabled = sending
        if (row.id === state.id) button.setAttribute('aria-current', 'true')
        recent.append(button)
      }
    }
    if (!recent.childElementCount) recent.append(label('empty'))
  }
  async function loadSessions() {
    const seq = ++requests
    try {
      const data = await request('sessions')
      if (seq !== requests) return
      sessions = data.items.filter(s => validId(s.id))
      historyStatus = ''
    } catch {
      if (seq !== requests || signal.aborted) return
      historyStatus = 'error'
    }
    listHistory()
  }
  async function openSession(id) {
    if (sending) return
    const seq = ++turns
    voice.setLanguage(config.language)
    speech.replaceChildren()
    replace.replaceChildren()
    status.replaceChildren()
    if (mobile.matches) toggleSide(false)
    reading = true
    updateInput()
    try {
      await resetTransaction()
      let rows = []
      if (id) {
        status.append(label('loading'))
        const data = await request('sessions/' + id + '/messages')
        if (seq !== turns) return
        rows = data.messages.filter(m => ['assistant', 'user'].includes(m.role)).map((m, i, list) =>
          m.role === 'user' ? { role: m.role, content: display(m.content) } :
            { role: m.role, reply: display(m.content), message_id: m.id, intent: m.intent,
              question: display(list[i-1]?.content) })
      }
      state.butlerConversation = ''
      state.id = id
      state.rows = rows
      input.value = ''
      status.replaceChildren()
      drawRows()
      listHistory()
    } catch {
      if (seq === turns && !signal.aborted) status.replaceChildren(label('error'), control('retry', () => openSession(id)))
    } finally {
      if (seq === turns) {
        reading = false
        updateInput()
      }
    }
  }
  function drawRows() {
    feed.replaceChildren()
    welcome.hidden = !!state.rows.length
    for (const row of state.rows) appendRow(row)
    bottom()
  }
  function appendRow(row) {
    if (row.role === 'user') return feed.append(el('div', 'bt-user', row.content))
    const body = el('div', 'bt-answer')
    const byline = el('div', 'bt-byline')
    byline.append(icon('book'), label('brand', 'strong'))
    // 有些回复末尾带齐镁页面路径，改用下方受控动作。
    const text = display(row.reply).replace(/(?:🔗\s*对应页面：)?\/qimei\/\?view=\w+/g, '').trim()
    body.append(byline)
    if (row.pending?.stage === 'awaiting_confirm') {
      const card = el('section', 'bt-card')
      card.append(el('strong', '', display(row.pending.summary)))
      const fields = el('dl', 'bt-preview')
      for (const [name, value] of Object.entries(row.pending.fields)) {
        fields.append(el('dt', '', display(name)), el('dd', '', display(value)))
      }
      card.append(fields, el('small', '', display(row.pending.confirm_hint)))
      body.append(card)
    } else body.append(renderMarkdown(text))
    if (!row.transaction) renderCards(body, row, { pages, label, control, fill, t: () => t })
    if (row.pending && row.pending === state.pending) {
      const controls = confirmation(row.pending, text => {
        if (sending || input.readOnly) return
        input.value = text
        updateInput()
        send()
      })
      if (controls) body.lastChild.append(controls)
    }
    const actions = el('div', 'bt-tools')
    const copy = control('copy', async () => {
      try {
        if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text)
        else {
          const field = el('textarea')
          field.value = text
          body.append(field)
          field.select()
          try {
            if (!document.execCommand('copy')) throw new Error()
          } finally { field.remove() }
        }
        copy.replaceChildren(icon('copy'), label('copied'))
        copy.disabled = true
        setTimeout(() => {
          copy.replaceChildren(icon('copy'), label('copy'))
          copy.disabled = false
        }, 2000)
      } catch { status.replaceChildren(label('error')) }
    }, 'copy')
    actions.append(copy)
    if (validId(row.message_id)) {
      const ratings = [1, -1].map(rating => {
        const key = rating === 1 ? 'like' : 'dislike'
        const button = control(key, async () => {
          if (button.disabled || row.rating === rating) return
          ratings.forEach(b => { b.disabled = true })
          try {
            await request('feedback', { body: { message_id: row.message_id, rating } })
            row.rating = rating
            ratings.forEach(b => b.setAttribute('aria-pressed', String(b === button)))
          } catch {
            if (body.isConnected) status.replaceChildren(label('error'))
          } finally { ratings.forEach(b => { b.disabled = false }) }
        }, key)
        button.setAttribute('aria-pressed', String(row.rating === rating))
        return button
      })
      actions.append(...ratings)
    }
    body.append(actions)
    feed.append(body)
  }

  async function send() {
    if (submit.disabled || sending || input.readOnly) return
    const content = input.value.trim()
    if (!content) return
    sending = true
    updateInput()
    replace.replaceChildren()
    speech.replaceChildren()
    status.replaceChildren()
    welcome.hidden = true
    const question = { role: 'user', content: display(content) }
    appendRow(question)
    const bubble = feed.lastChild
    const wait = el('div', 'bt-wait')
    wait.append(icon('book'), el('i'), el('i'), el('i'), label('loading'))
    feed.append(wait)
    follow()
    try {
      const path = chatPath(content, state)
      if (path === transactions) {
        const data = await api(path, { token, signal, body: {
          query: content, conversation_id: state.conversation, pending_action: state.pending
        } })
        if (!data?.answer) throw new Error()
        feed.querySelector('.chat-confirm')?.remove()
        state.pending = data.pending_action
        state.conversation = data.conversation_id
        state.followups = data.followups
        const row = { role: 'assistant', transaction: true, reply: display(data.answer), pending: state.pending }
        state.rows.push(question, row)
        appendRow(row)
        input.value = ''
        return
      }
      let row
      if (path === specialized) {
        const answer = await request('messages', { body: { content, language: config.language, session_id: state.id ?? null } })
        if (typeof answer?.reply !== 'string' || (answer.session_id != null && !validId(answer.session_id))) throw new Error()
        state.id = answer.session_id ?? state.id
        loadSessions()
        if (!shouldFallbackToButler(answer)) {
          const { message_id, intent, reply, data, actions, suggestions, resources, notice } = answer
          row = { role: 'assistant', question: question.content, privateCare: isCare(answer),
            message_id, intent, reply, data, actions, suggestions, resources, notice }
        }
      }
      if (!row) {
        const result = await api(naturalChat, { token, signal, body: butlerRequest(content, config.language, state) })
        if (!display(result?.answer)) throw new Error()
        state.butlerConversation = result.conversation_id || ''
        row = { role: 'assistant', reply: display(result.answer) }
      }
      appendRow(row)
      state.rows.push(question, row)
      input.value = ''
    } catch (error) {
      if (signal.aborted) return
      if (error.status === 401) return expire()
      bubble.remove()
      if (error.status === 409 && state.pending) {
        state.pending = null
        feed.querySelector('.chat-confirm')?.remove()
        input.value = ''
        status.textContent = '预览已失效或记录有变，请重新核对。'
        return
      }
      welcome.hidden = !!state.rows.length
      status.replaceChildren(label('failed'), control('retry', send))
    } finally {
      wait.remove()
      sending = false
      if (!signal.aborted) {
        updateInput()
        follow()
      }
    }
  }

  function modal(key) {
    if (mobile.matches) toggleSide(false)
    voice.stop()
    const close = control('close', () => dialog.close(), 'close', true)
    close.className = 'close'
    dialog.setAttribute('aria-label', t[key])
    dialog.replaceChildren(label(key, 'h2'), close)
    if (!dialog.open) dialog.showModal()
  }
  function settings() {
    modal('settings')
    const select = el('select')
    populate(select)
    const links = el('details')
    links.append(label('ledgers', 'summary'))
    for (const key of pages) {
      const a = label(key, 'a')
      a.href = '#student/' + key
      links.append(a)
    }
    dialog.append(select, label('mic', 'h3'), label('disclosure', 'p'),
      label(window.isSecureContext ? 'secure' : 'insecure', 'small'))
    if (window.isSecureContext && voice.state === 'unsupported') dialog.append(label('unsupported', 'p'))
    if (config.ui.notice) dialog.append(el('p', '', config.ui.notice))
    if (languageError.childElementCount) dialog.append(label('offline'))
    dialog.append(links)
  }
  function showMemories() {
    modal('memories')
    const tabs = el('div', 'bt-tabs')
    const list = el('div')
    const info = el('div', 'bt-alert')
    info.setAttribute('role', 'status')
    const clear = control('clear', () => remove())
    clear.className = 'bt-danger'
    dialog.append(tabs, info, list, clear)
    let current, seq = 0, writing = false
    for (const key of ['active', 'proposed', 'all']) tabs.append(control(key, () => load(key)))

    async function load(key) {
      if (writing) return
      const index = ++seq
      current = key
      for (const button of tabs.children) button.setAttribute('aria-pressed', String(button.firstChild.dataset.label === key))
      info.replaceChildren(label('loading'))
      list.replaceChildren()
      clear.hidden = true
      try {
        const { items } = await request('memories?status=' + key)
        if (index !== seq || !list.isConnected) return
        info.replaceChildren()
        if (!items.length) list.append(label('empty'))
        for (const item of items) {
          if (!validId(item.id)) continue
          const entry = el('div', 'bt-entry')
          entry.append(el('p', '', display(item.content)))
          if (item.status === 'proposed') {
            entry.append(control('confirm', () => save(item, 'confirm')), control('reject', () => save(item, 'reject')))
          }
          if (item.status === 'active') entry.append(control('correct', () => edit(item)))
          if (item.status !== 'deleted') entry.append(control('remove', () => remove(item)))
          list.append(entry)
        }
        clear.hidden = false
      } catch {
        if (index === seq) info.replaceChildren(label('error'), control('retry', () => load(key)))
      }
    }
    function review(prompt, content, accept) {
      clear.hidden = true
      info.replaceChildren()
      list.replaceChildren(label(prompt, 'strong'), el('p', '', display(content)),
        control('confirm', accept), control('cancel', () => load(current)))
    }
    function remove(item) {
      review(item ? 'forget' : 'purge', item?.content, () => save(item, 'delete'))
    }
    function edit(item) {
      const field = el('textarea')
      field.value = display(item.content)
      field.maxLength = 200
      field.setAttribute('aria-label', t.correct)
      const preview = control('preview', () => save(item, 'correct', { content: field.value.trim(), confirmed: false }))
      clear.hidden = true
      info.replaceChildren()
      list.replaceChildren(field, preview, control('cancel', () => load(current)))
      field.focus()
    }
    async function save(item, action, body) {
      if (writing) return
      writing = true
      info.replaceChildren(label('loading'))
      const buttons = dialog.querySelectorAll('button:not(.close),textarea')
      buttons.forEach(b => { b.disabled = true })
      const base = 'memories' + (item ? '/' + item.id : '')
      try {
        const result = action === 'delete' ? await request(base, { method: 'DELETE' })
          : await request(base + '/' + action, { method: 'POST', body })
        if (!list.isConnected || !dialog.open) return
        if (action === 'correct' && (result?.confirmed !== body.confirmed || result.supersedes_id !== item.id)) throw new Error()
        if (body?.confirmed === false) {
          if (!result.content || display(result.content) !== result.content) throw new Error()
          review('preview', result.content, () => save(item, 'correct', { content: result.content, confirmed: true }))
          return
        }
        writing = false
        load(current)
      } catch { info.replaceChildren(label('error')) }
      finally {
        writing = false
        buttons.forEach(b => { b.disabled = false })
      }
    }
    load('active')
  }

  translate()
  drawRows()
  if (!state.config) changeLanguage()
  request('popular-questions').then(({ items }) => {
    if (Array.isArray(items)) {
      popular = items
      drawChips()
    }
  }).catch(() => {}) // 热门统计不可用时继续使用当前语言模板。
}
