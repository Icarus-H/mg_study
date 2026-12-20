import { api } from './api.js'
import { safeText, sessionToken, setSession, clearSession, clearCredential } from './storage.js'
import { createCompanion } from './companion.js'
import { createIdentity } from './identity.js'
import { renderGuardian } from './lifecycle-hub.js'
import { renderStudent } from './student.js'

const $ = selector => document.querySelector(selector)
const companion = createCompanion({ navigate, expire })
const identity = createIdentity({ api, safeText, accept, expire, enter })
let session = new AbortController()
let profile, token, returnPage, studentView
let events = []
const search = $('#search')
const signup = $('#signup')
const registration = $('#signup form')

function node(tag, text, className) {
  const el = document.createElement(tag)
  if (text != null) el.textContent = safeText(text)
  if (className) el.className = className
  return el
}

function button(text, click, style) {
  const el = node('button', text, style)
  el.type = 'button'
  el.onclick = click
  return el
}

const guardian = user => ['guardian','parent','guardian_parent'].includes(user?.role_code)

function canEnter(user) {
  return user?.role_code === 'student' && user.can_enter_student_center === true
}

function backToSite() {
  const { hash, y } = returnPage
  navigate(hash)
  scrollTo(0, y)
}

function renderHeader() {
  const user = $('#user')
  user.replaceChildren()
  $('.mast nav').hidden = $('footer').hidden = !!returnPage
  if (returnPage) {
    user.append(button('返回官网', backToSite, 'secondary'))
  }
  if (!profile) {
    user.append(button('登录 / 注册', identity.login, 'secondary'))
    return
  }
  if (canEnter(profile) && !returnPage) user.append(button('进入正式学生中心', enter, 'primary'))
  if (guardian(profile)) user.append(button(location.hash === '#guardian' ? '返回官网' : '监护人中心',
    () => navigate(location.hash === '#guardian' ? '' : '#guardian'), 'primary'))
  const menu = node('details')
  const link = node('a', '个人中心')
  link.href = '#account'
  link.onclick = () => { menu.open = false }
  const controls = node('div')
  const exit = button('退出登录', logout)
  controls.append(link, exit)
  identity.options().then(config => {
    if (!menu.isConnected || config?.quick_login_enabled !== true) return
    exit.before(button('切换演示身份', () => {
      menu.open = false
      identity.login()
    }))
  })
  menu.append(node('summary', profile.real_name || '您'), controls)
  user.append(menu)
}

document.addEventListener('click', event => {
  const menu = $('#user details')
  if (menu && !menu.contains(event.target)) menu.open = false
})

function clearIdentity(options) {
  session.abort()
  studentView?.abort()
  companion.reset()
  identity.reset()
  signup.close()
  registration.reset()
  search.reset()
  clearSession(options)
  $('#center').replaceChildren()
  $('#user').replaceChildren()
  $('#status').textContent = ''
  profile = token = returnPage = undefined
  session = new AbortController()
}

function mount(user, credential) {
  profile = user
  token = credential
  if (token) setSession(token)
  renderHeader()
  mountCompanion()
  route()
}

function mountCompanion() {
  if (guardian(profile)) return
  companion.mount({ role: profile?.role_code || 'visitor', token, signal: session.signal,
    profile, canEnter: canEnter(profile) })
}

function expire() {
  clearIdentity({ preserveProspect: !profile || profile.role_code === 'prospect' })
  history.replaceState(null, '', location.pathname)
  mount()
  $('#status').textContent = '会话已失效，请重新登录。'
  identity.login()
}

async function accept(data, entry) {
  const activated = profile?.role_code === 'prospect' && data.role_code === 'student'
    && profile.user_id === data.user_id
  const sameProspect = data.role_code === 'prospect' &&
    (!profile || (profile.role_code === 'prospect' && profile.user_id === data.user_id))
  clearIdentity({ preserveProspect: sameProspect && data.user_id != null, prospectId: data.user_id })
  if (!data.session_token || (!guardian(data) && !['prospect', 'student'].includes(data.role_code))) return expire()
  const { session_token, ...user } = data
  if (location.hash === '#account/activate' && user.role_code === 'student') {
    history.replaceState(null, '', '#account')
  }
  if (guardian(user)) history.replaceState(null, '', '#guardian')
  else if (location.hash === '#guardian') history.replaceState(null, '', location.pathname)
  if (activated) return restore(session_token)
  if (entry && canEnter(user) && /^#student(?:\/|$)/.test(location.hash)) {
    returnPage = { hash: '', y: 0, conversation: { rows: [], draft: '' }, entry }
  }
  mount(user, session_token)
}

async function restore(credential = sessionToken()) {
  const params = new URLSearchParams(location.search)
  const ticket = params.get('wecom_ticket')
  const signal = session.signal
  if (ticket !== null) {
    const entry = { attach: params.get('attach'), id: params.get('id') }
    const hash = location.hash
    history.replaceState(null, '', location.pathname + hash)
    clearCredential()
    let data
    try {
      data = await api('/api/junqin/wecom/h5-bridge/exchange', { signal, body: { ticket } })
      if (!data?.session_token) throw new Error()
    } catch {
      if (signal.aborted) return
      history.replaceState(null, '', location.pathname)
      mount()
      $('#status').textContent = '企微免密链接已失效或已使用，请从企业微信重新打开。'
      return
    }
    if (!['student', 'prospect'].includes(data.role_code)) {
      history.replaceState(null, '', location.pathname)
      mount()
      const link = node('a', '前往员工工作台')
      link.href = '/workbench/'
      $('#status').replaceChildren('这是员工账号，请在工作台登录。', link)
      return
    }
    const target = data.role_code === 'prospect' ? '#account' :
      [hash, data.target_hash].find(value => /^#student(?:\/|$)/.test(value)) || '#student/overview'
    history.replaceState(null, '', location.pathname + target)
    return accept(data, entry)
  }
  if (!credential) return mount()
  try {
    const user = await api('/api/junqin/auth/me', { token: credential, signal })
    if (!guardian(user) && !['student', 'prospect'].includes(user.role_code)) return expire()
    mount(user, credential)
  } catch {
    if (!signal.aborted) expire()
  }
}

async function logout() {
  const old = token
  clearIdentity()
  history.replaceState(null, '', location.pathname)
  mount()
  scrollTo(0, 0)
  const signal = session.signal
  try {
    await api('/api/junqin/auth/logout', { token: old, body: {} })
  } catch (error) {
    if (!signal.aborted && error.status !== 401) {
      $('#status').textContent = '已清除本页会话，服务端退出未确认。请检查网络。'
    }
  }
}

// 手动点击后再核验。仅在本页保留本次进入许可，离开中心即失效。
async function enter(event, destination = '#student') {
  if (!canEnter(profile) || returnPage) return
  const signal = session.signal
  const origin = location.hash
  const trigger = event?.currentTarget
  if (trigger) trigger.disabled = true
  try {
    const user = await api('/api/junqin/auth/me', { token, signal })
    if (signal.aborted || returnPage || origin !== location.hash) return
    if (!canEnter(user) || user.user_id !== profile.user_id) return expire()
    const changed = ['visible_modules', 'capabilities'].some(key =>
      JSON.stringify(user[key]) !== JSON.stringify(profile[key]))
    profile = user
    if (changed) {
      session.abort()
      companion.reset()
      session = new AbortController()
      mountCompanion()
    }
    returnPage = { hash: origin, y: scrollY, conversation: { rows: [], draft: '' } }
    $('#status').textContent = ''
    renderHeader()
    navigate(destination)
  } catch (error) {
    if (signal.aborted) return
    if ([401, 403].includes(error.status)) return expire()
    $('#status').textContent = '暂时无法核验学籍，请稍后重试。'
  } finally {
    if (trigger) trigger.disabled = false
  }
}

function navigate(hash, prefill) {
  if (hash.startsWith('#student') && !returnPage) {
    if (!canEnter(profile)) return
    const prompt = node('dialog')
    prompt.setAttribute('aria-label', '学生服务')
    const controls = node('div', null, 'actions')
    controls.append(button('进入正式学生中心', event => {
      prompt.close()
      enter(event, hash)
    }, 'primary'), button('留在官网', () => prompt.close(), 'secondary'))
    prompt.append(node('p', '此服务需要进入正式学生中心，稍后可返回官网继续浏览。'), controls)
    prompt.onclose = () => prompt.remove()
    $('#center').append(prompt)
    prompt.showModal()
    return
  }
  history.pushState(null, '', hash || location.pathname)
  route(prefill, true)
}

function route(prefill, fromCard = false) {
  const hash = location.hash
  studentView?.abort()
  $('#center').replaceChildren()
  identity.reset()
  if (!returnPage && /^#student(?:\/|$)/.test(hash)) {
    history.replaceState(null, '', location.pathname)
    if (canEnter(profile)) return enter(null, hash)
    if (!profile) return identity.login()
    $('#status').textContent = '正式学生登录后可进入学生中心。'
  }
  if (returnPage && canEnter(profile) && /^#student(?:\/|$)/.test(hash)) {
    $('#public').hidden = $('#account').hidden = true
    studentView = new AbortController()
    const signal = AbortSignal.any([session.signal, studentView.signal])
    renderStudent({ root: $('#center'), profile, token, signal, expire, node, button,
      back: backToSite, conversation: returnPage.conversation })
    scrollTo(0, 0)
    return
  }
  if (returnPage) {
    returnPage = undefined
    renderHeader()
  }
  if (guardian(profile)) renderHeader()
  if (hash === '#guardian') {
    $('#public').hidden = $('#account').hidden = true
    studentView = new AbortController()
    const signal = AbortSignal.any([session.signal, studentView.signal])
    renderGuardian($('#center'), {token, signal, authorized:guardian(profile), login:identity.login})
    scrollTo(0,0)
    return
  }
  const personal = ['#account', '#account/activate'].includes(hash)
  const showAccount = personal && !!profile
  $('#account').hidden = !showAccount
  $('#public').hidden = showAccount
  if (showAccount) {
    identity.account(profile, token, session.signal, hash === '#account/activate', prefill)
    scrollTo(0, 0)
  } else if (personal) {
    identity.login()
  } else if (['#projects', '#events', '#faq'].includes(hash)) {
    $(hash).scrollIntoView()
    const event = events.find(item => item.id === prefill?.event_id)
    if (hash === '#events' && event) signupFor(event, prefill.remark)
  } else if (hash) {
    history.replaceState(null, '', location.pathname)
    scrollTo(0, 0)
  } else if (fromCard) scrollTo(0, 0)
}
window.addEventListener('hashchange', () => route())

search.onsubmit = event => {
  event.preventDefault()
  const question = $('input[type=search]').value.trim()
  if (question) {
    companion.ask(question)
    search.reset()
  }
}
for (const chip of document.querySelectorAll('.shortcuts button')) {
  chip.onclick = () => companion.ask(chip.dataset.query, chip.dataset.intent)
}

function renderProjects(projects) {
  const filters = $('#filters')
  const list = $('#project-list')
  const categories = ['全部', ...new Set(projects.map(p => p.category).filter(Boolean))]
  function filter(category) {
    for (const [index, tab] of Array.from(filters.children).entries()) {
      tab.setAttribute('aria-pressed', String(categories[index] === category))
    }
    const items = category === '全部' ? projects : projects.filter(p => p.category === category)
    const grid = node('div', null, 'courses')
    list.replaceChildren(grid)
    let offset = 0
    const more = button('查看更多项目', showMore, 'secondary more')
    function showMore() {
      for (const p of items.slice(offset, offset + 6)) {
        const article = node('article')
        const line = node('div', null, 'meta')
        line.append(node('strong', p.category), node('span', p.duration))
        const info = node('div', null, 'course-end')
        info.append(node('b', p.price == null ? '费用请咨询' : '¥ ' + Number(p.price).toLocaleString('zh-CN')),
          button('咨询此项目', () => companion.ask('我想了解「' + safeText(p.project_name) + '」的申请条件和费用。', 'course_recommend')))
        article.append(line, node('h3', p.project_name), node('p', p.description),
          node('p', '适合 ' + p.target_audience, 'audience'), node('small', p.tags?.join('　')), info)
        grid.append(article)
      }
      offset += 6
      if (offset < items.length) list.append(more)
      else more.remove()
    }
    showMore()
  }
  filters.replaceChildren(...categories.map(name => button(name, () => filter(name))))
  filter('全部')
}

function renderEvents(items) {
  events = items
  const list = $('#event-list')
  list.replaceChildren()
  for (const event of items) {
    const row = node('article', null, 'event')
    const date = node('time', event.start_time.slice(0, 10).replaceAll('-', '.'))
    date.append(node('small', event.start_time.slice(11, 16) + ' – ' +
      event.end_time.slice(event.end_time.slice(0, 10) === event.start_time.slice(0, 10) ? 11 : 0, 16)))
    const info = node('div')
    const mode = { online: '线上', offline: '线下' }[event.event_type] || event.event_type
    info.append(node('h3', event.event_name), node('p', event.description), node('small', mode + ' · ' + event.location))
    const action = node('div', null, 'book')
    action.append(node('small', event.is_full ? '名额已满' : '余 ' + event.remaining + ' / ' + event.max_participants + ' 席'),
      button(event.is_full ? '申请候补' : '报名参加', () => signupFor(event), 'secondary'))
    row.append(date, info, action)
    list.append(row)
  }
}

function signupFor(event, remark = '') {
  const signal = session.signal
  const form = registration
  const submit = $('#signup .primary')
  const edit = $('#signup .secondary')
  const notice = $('#signup .notice')
  const fields = form.elements
  const controller = new AbortController()
  signup.onclose = () => {
    controller.abort()
    form.reset()
    notice.textContent = ''
  }
  $('#signup .close').onclick = () => signup.close()
  $('#signup h3').textContent = safeText(event.event_name)
  $('#signup .receipt').textContent = ''
  form.hidden = false
  fields.remark.value = safeText(remark).slice(0, 255)
  let preview = false
  function review(on) {
    preview = on
    for (const input of form.querySelectorAll('input')) input.readOnly = on
    submit.disabled = false
    edit.hidden = !on
    submit.textContent = on ? '确认报名' : '核对报名信息'
    notice.textContent = on ? '请核对姓名、联系方式和场次，确认后将提交报名。' : ''
  }
  edit.onclick = () => review(false)
  form.oninput = () => review(false)
  review(false)
  form.onsubmit = async e => {
    e.preventDefault()
    if (submit.disabled) return
    const body = Object.fromEntries(new FormData(form))
    for (const key in body) body[key] = body[key].trim()
    if (!body.customer_name || !body.contact_info) {
      notice.textContent = '请填写姓名和联系方式。'
      return
    }
    if (!preview) return review(true)
    submit.disabled = edit.disabled = true
    try {
      const data = await api('/api/lvqing/events/' + Number(event.id) + '/register', {
        body, token, signal: AbortSignal.any([signal, controller.signal])
      })
      const status = data.status || data.registration_status
      if (!['registered', 'waitlisted'].includes(status)) throw new Error()
      $('#signup .receipt').textContent = status === 'registered' ? '已报名，欢迎参加。' : '已加入候补，第 ' + Number(data.waitlist_position) + ' 位。'
      form.reset()
      form.hidden = true
      load('event')
    } catch (error) {
      if (signal.aborted || controller.signal.aborted) return
      if (token && error.status === 401) return expire()
      notice.textContent = '未确认报名结果，请核对信息或联系顾问确认是否已报名。'
    } finally {
      submit.disabled = edit.disabled = false
    }
  }
  signup.showModal()
}

async function load(kind) {
  const project = kind === 'project'
  const list = $('#' + kind + '-list')
  const count = $('#' + kind + '-count')
  try {
    const data = await api(project ? '/api/lvqing/projects' : '/api/lvqing/events?include_ended=false')
    const items = project ? data.projects : data.events
    count.textContent = items.length + (project ? ' 项' : ' 场')
    if (!items.length) list.textContent = project ? '暂无在招项目。' : '近期暂无活动。'
    else if (project) renderProjects(items)
    else renderEvents(items)
  } catch {
    count.textContent = '—'
    list.replaceChildren(node('p', '暂时无法读取目录。'), button('重新加载', () => load(kind), 'secondary'))
  }
}

async function loadFaqs() {
  const filters = $('#faq-filters')
  const list = $('#faq-list')
  filters.replaceChildren()
  list.textContent = '正在读取常见问题…'
  function retry(message) {
    list.replaceChildren(node('p', message), button('重新加载', loadFaqs, 'secondary'))
  }
  try {
    const { faqs, categories } = await api('/api/junqin/portal/faqs', { signal: AbortSignal.timeout(8000) })
    if (!faqs.length) return retry('暂无常见问题。')
    const options = [null, ...categories]
    function filter(category) {
      for (const [i, tab] of Array.from(filters.children).entries()) {
        tab.setAttribute('aria-pressed', String(category === options[i]))
      }
      list.replaceChildren()
      for (const item of faqs) {
        if (category !== null && item.category !== category) continue
        const row = node('details')
        row.append(node('summary', item.question), node('p', item.answer),
          button('追问镁学助手', () => companion.ask(item.question, 'faq')))
        list.append(row)
      }
    }
    filters.append(...options.map(name => button(name ?? '全部', () => filter(name))))
    filter(null)
  } catch {
    retry('暂时无法读取常见问题。')
  }
}

Promise.all([restore(), load('project'), load('event'), loadFaqs()]).then(() => {
  if (['#projects', '#events', '#faq'].includes(location.hash)) $(location.hash).scrollIntoView()
})
