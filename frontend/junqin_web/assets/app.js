import { $, esc, icon, action, empty, key, info } from './ui.js'
import { endpoints, businessViews, business, detail, edits, change, creation, mutation, summaryCard, reviewConfirm, guide, results } from './business.js'
import { visibleModules, welcome, signin, webLayout, mpLayout, account, mailbox, noticeTarget,
  inbox, chat, integrations, logTable, reserved, uploadPanel } from './panels.js'

const mode = document.body.dataset.mode
const compact = mode !== 'web'
const storage = 'junqin-session'
const bridge = '/wecom/h5-bridge/exchange'
const dialog = $('#dialog')
const s = {
  compact, user: null, role: null, token: sessionStorage.getItem(storage),
  notes: [], todos: [], page: '', kind: '', rows: [], month: new Date(), day: null, filter: 'all',
  messages: [], conversation: '', loading: false,
  query: '', sort: 'priority', hideMore: false,
}
const params = new URLSearchParams(location.search)
let initialTarget = params.get('view')
let focusId = Number(params.get('id'))
let revision = 0
let pollTimer, toastTimer, reviewPreview

if (compact && /MicroMessenger|Android|iPhone|iPad|Mobile/i.test(navigator.userAgent)) document.body.dataset.mode = 'h5'

function toast(text) {
  clearTimeout(toastTimer)
  const node = $('#toast')
  if (dialog.open) dialog.append(node)
  else $('#shell').append(node)
  node.textContent = text
  node.classList.add('show')
  toastTimer = setTimeout(() => node.classList.remove('show'), 3800)
}
function close() {
  if (dialog.contains($('#toast'))) $('#shell').append($('#toast'))
  dialog.close()
  dialog.replaceChildren()
}
function open(title, body) {
  close()
  dialog.innerHTML = `<header><h2 id="dialog-title">${esc(title)}</h2>
    ${action('close',icon('close'),'quiet','aria-label="关闭"')}</header><div class="dialog-body">${body}</div>`
  dialog.showModal()
  dialog.scrollTop = 0
  if (!compact && matchMedia('(min-width: 800px)').matches) {
    dialog.querySelector('input:not([type="radio"]), select, textarea')?.focus({ preventScroll:true })
  }
}

async function api(path, body, method = body ? 'POST' : 'GET') {
  const token = s.token
  const headers = { 'Content-Type':'application/json' }
  if (token && path !== bridge) headers['X-Session-Token'] = token
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), path === '/dify/chat' ? 55000 : 30000)
  try {
    const res = await fetch('/api/junqin' + path, {
      method, headers, signal: controller.signal,
      body: body ? JSON.stringify(body) : undefined,
    })
    const result = await res.json().catch(() => null)
    if (token !== s.token) throw new Error('身份已切换，请重新操作。')
    if (!res.ok || result?.code !== 0) {
      if (res.status === 401 && token && path !== '/auth/login' && path !== bridge) logout()
      throw new Error(result?.message || '请求未完成，请检查输入并重试。')
    }
    return result.data
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('请求超时，请稍后重试。')
    if (e instanceof TypeError) throw new Error('暂时无法连接服务，请检查网络。')
    throw e
  } finally { clearTimeout(timer) }
}

function logout() {
  close()
  clearTimeout(pollTimer)
  revision++
  s.user = s.role = s.token = null
  s.notes = s.rows = s.messages = s.todos = []
  s.conversation = ''
  sessionStorage.removeItem(storage)
  $('#app').innerHTML = welcome(s)
}
async function enter(user, fresh = true) {
  close()
  revision++
  if (s.user) $('#app').replaceChildren()
  s.user = user
  s.token = user.session_token || s.token
  s.role = user.role_code
  s.views = businessViews(user)
  s.modules = visibleModules(user,s.views)
  s.demoEnabled = user.demo_enabled
  s.hideMore = false
  sessionStorage.setItem(storage, s.token)
  s.messages = []
  s.conversation = ''
  s.notes = []
  s.todos = []
  s.rows = []
  s.sort = 'priority'
  reviewPreview = null
  s.month = new Date()
  if (compact) s.mode = (await api('/wechat/mode')).mode
  const target = initialTarget || (!fresh && hashTarget())
  initialTarget = ''
  await navigate(target)
}

function hashTarget() {
  const page = location.hash.slice(1)
  return page === 'manage' && s.modules?.includes('manage') ? history.state?.kind || page : page
}

async function navigate(page, id = focusId) {
  if (!s.user) return
  close()
  document.body.classList.remove('nav-open')
  const allowed = Object.hasOwn(s.views,page) || (compact && ['inbox','upload'].includes(page))
    || (s.modules.includes(page) && (!compact || ['manage','chat'].includes(page)))
  if (!allowed) {
    page = compact ? 'inbox' : s.modules[0]
    id = 0
  }
  s.page = s.modules.includes('manage') && Object.hasOwn(s.views,page) ? 'manage' : page
  s.kind = page === 'manage' ? Object.keys(s.views)[0] : page
  // Web 综管的子页签随历史记录恢复，移动端仍用业务类型作路由。
  const route = compact ? page : s.page
  const attach = params.get('attach')
  s.attachment = compact && s.role === 'student' && ['leave','feedback'].includes(page)
    && /^https?:\/\//i.test(attach) && attach.length <= 512 ? attach : ''
  params.delete('attach')
  params.delete('view')
  if (!id) params.delete('id')
  const query = compact && params.toString() ? '?' + params : ''
  history.replaceState(route === 'manage' ? { kind:s.kind } : null,'',`${location.pathname}${query}#${route}`)
  resetFilters()
  s.rows = []
  focusId = 0
  await load(id)
  if (!compact) window.scrollTo(0,0)
}

function resetFilters() {
  s.day = null
  s.filter = 'all'
  s.query = ''
}

function updateResults() {
  const {count,body} = results(s)
  $('#total').textContent = count
  $('#results').innerHTML = body
}

function replaceContent(target, html) {
  const opened = new Set(Array.from(target.querySelectorAll('.ops-receipt[open]'), item => item.dataset.id))
  target.innerHTML = html
  if (opened.size) {
    for (const receipt of target.querySelectorAll('.ops-receipt')) receipt.open = opened.has(receipt.dataset.id)
  }
}

function render(html) {
  replaceContent($('#app'), compact ? mpLayout(s,html) : webLayout(s,html))
  if (!compact) {
    const menu = $('.other-services')
    menu?.addEventListener('toggle', () => { if (menu.isConnected) s.hideMore = !menu.open })
  }
  const flow = $('.messages') || $('.stream')
  if (flow) flow.scrollTop = flow.scrollHeight
}
function renderList() {
  const current = document.activeElement
  const keepFocus = current?.matches(':focus-visible')
  render(business(s))
  if (keepFocus && current.dataset.action) {
    const match = [...document.querySelectorAll('[data-action]')].find(el =>
      el.dataset.action === current.dataset.action && el.dataset.value === current.dataset.value)
    const next = match || $('#content')
    next?.focus({ preventScroll:true })
  }
}
function record(id) { return s.rows.find(r => r.id === Number(id)) }

async function load(id) {
  const ticket = ++revision
  clearTimeout(pollTimer)
  let html
  try {
    const requests = [api('/notifications')]
    if (s.page === 'upload') requests.push(api('/wecom/media'),api('/wecom/portal'))
    if (Object.hasOwn(endpoints,s.kind)) requests.push(api(endpoints[s.kind]))
    if (s.page === 'integration') requests.push(api('/integration/health'),api('/integration/logs'))
    const [notes, data, extra] = await Promise.all(requests)
    if (ticket !== revision) return
    s.notes = notes
    if (s.page === 'integration') {
      html = integrations(data.connectors,extra)
      scheduleRefresh(ticket,extra)
    } else if (s.page === 'upload') html = uploadPanel(s,data,extra.max_upload_mb)
    else if (s.page === 'chat') html = chat(s)
    else if (s.page === 'inbox' && compact) html = inbox(s)
    else if (Object.hasOwn(endpoints,s.kind)) {
      s.rows = data
      html = business(s)
    } else html = reserved(s.page)
    render(html)
    if (id) {
      const row = record(id)
      if (row) open(...detail(s.kind,row,s.user))
    }
  } catch (e) {
    if (ticket === revision && s.user) render(`<section class="panel placeholder">
      ${empty(e.message,'emergency')}${action('reload','重新加载')}</section>`)
  }
}

function scheduleRefresh(ticket, logs, attempts = 0) {
  if (!logs.some(log => ['pending','retrying'].includes(log.status)) || attempts >= 30) return
  pollTimer = setTimeout(async () => {
    try {
      const next = await api('/integration/logs')
      if (ticket !== revision) return
      replaceContent($('#logs'), logTable(next))
      if (next.some(log => ['pending','retrying'].includes(log.status))) scheduleRefresh(ticket,next,attempts+1)
      else if (!document.activeElement?.matches('[data-connector]')) await load()
    } catch (e) { if (ticket === revision) toast(e.message) }
  },1000)
}

async function platform(name, value) {
  if (name === 'scan') {
    const r = await api('/scheduler/scan',{})
    toast(`已扫库，催办请假 ${r.leave_approval} 条、投诉 ${r.complaint_follow} 条。`)
  } else if (name === 'reconcile') {
    const r = await api('/integration/reconcile',{})
    toast(`匹配 ${r.matched} 条，差异 ${r.mismatch} 条，已重新入队 ${r.requeued} 条。`)
  } else if (name === 'sync') {
    await api('/integration/sync',{ connector_code:value, idempotency_key:key() })
    toast('同步任务已提交。')
  }
  await load()
}

async function ask(query) {
  if (!query || s.loading) return
  const ticket = revision
  const payload = { query }
  if (s.conversation) payload.conversation_id = s.conversation
  s.loading = true
  s.messages.push({ mine:true, text:query })
  render(chat(s))
  try {
    const response = await api('/dify/chat',payload)
    s.conversation = response.conversation_id
    s.messages.push({ text:response.answer, source:response.source })
  } catch (e) {
    if (ticket === revision) s.messages.push({ text:e.message })
  } finally {
    s.loading = false
    if (ticket === revision) {
      render(chat(s))
      if (!compact) $('input[name=query]')?.focus({ preventScroll:true })
    }
  }
}

function takeAttachment() {
  const url = s.attachment
  s.attachment = ''
  $('#pending-attachment')?.remove()
  return url
}

async function click(button) {
  const { action: name, value, id } = button.dataset
  if (name === 'role') return enter(await api('/demo/switch-role',{ role_code:value }))
  if (name === 'login') return open(...signin(value))
  if (name === 'send') {
    const field = dialog.querySelector('[name=phone]')
    if (field.reportValidity()) toast((await api('/auth/sms/send',{ phone:field.value })).message)
    return
  }
  if (name === 'close') return close()
  if (name === 'menu') {
    const desktop = matchMedia('(min-width: 1081px)').matches
    document.body.classList.toggle(desktop ? 'nav-hidden' : 'nav-open')
    if (document.body.classList.contains('nav-open')) $('#sidebar a')?.focus()
    return
  }
  if (name === 'guide') return open(...guide(s.kind))
  if (name === 'account') return open('通知与账号',account(s))
  if (name === 'customer') {
    const channel = value === 'wenhao' ? '文浩（wenhao）的微信客服渠道' : '吕庆（lvqing）的智能客服'
    return open('客服预留入口', `<p>${channel}尚未接入。当前模拟器不会向客服发送消息。</p>`)
  }
  if (name === 'oauth') {
    const { url } = await api('/wechat/oauth/start',{})
    if (new URL(url).origin !== 'https://open.weixin.qq.com') throw new Error('微信授权地址无效。')
    location.assign(url)
    return
  }
  if (name === 'popup') {
    const popup = document.getElementById(value)
    popup.hidden = !popup.hidden
    return
  }
  if (name === 'inbox') return navigate('inbox')
  if (name === 'upload') return navigate('upload')
  if (name === 'copy-link') {
    try {
      await navigator.clipboard.writeText(value)
      toast('已复制材料链接。')
    } catch {
      window.prompt('请长按复制材料链接',value)
    }
    return
  }
  if (name === 'notifications' || name === 'mailbox') {
    if (value === 'todos') s.todos = await api('/todos')
    else s.notes = await api('/notifications')
    return open('消息中心',mailbox(s,value))
  }
  if (name === 'note' || name === 'todo') {
    const list = name === 'todo' ? s.todos : s.notes
    const target = noticeTarget(list.find(n => n.id === Number(id)),s.views)
    return navigate(target?.view,target?.id)
  }
  if (name === 'reload') return load()
  if (name === 'question') return ask(value)
  if (name === 'reset-chat' && !s.loading) {
    s.messages = []
    s.conversation = ''
    return render(chat(s))
  }
  if (['sync','scan','reconcile'].includes(name)) return platform(name,value)
  if (name === 'kind') return navigate(value)
  if (name === 'clear-filters') { resetFilters(); return renderList() }
  if (name === 'sort') {
    s.sort = s.sort === 'priority' ? 'time' : 'priority'
    return renderList()
  }
  if (name === 'filter') { s.filter = value; return renderList() }
  if (name === 'day') {
    s.day = s.day === value ? null : value
    s.month = new Date(value + 'T12:00')
    return renderList()
  }
  if (['today','prev','next','clear-day'].includes(name)) {
    s.day = null
    if (name === 'today') s.month = new Date()
    if (name === 'prev' || name === 'next') {
      s.month = new Date(s.month.getFullYear(), s.month.getMonth() + (name === 'prev' ? -1 : 1), 1)
    }
    return renderList()
  }
  if (name === 'create') {
    const students = s.kind === 'scores' ? await api('/students') : []
    open(...creation(s.kind,students,takeAttachment()))
    const form = dialog.querySelector('form')
    if (form) form.dataset.key = key()
  }
  if (name === 'summary') {
    const field = dialog.querySelector('[name=content]')
    if (!field.reportValidity()) return
    const content = field.value.trim()
    const r = await api('/feedback/preview',{ content })
    if (field.isConnected && field.value.trim() === content) {
      const summary = $('#summary')
      summary.innerHTML = summaryCard(r.summary,r.category,r.summary_source)
      summary.scrollIntoView({block:'nearest'})
    }
  }
  if (name === 'detail') return open(...detail(s.kind,record(id),s.user))
  if (edits.includes(name)) {
    open(...change(name,record(id),s.kind,name === 'supplement' ? takeAttachment() : ''))
  }
}

async function uploadFile(form) {
  const field = form.elements.file
  const file = field.files[0]
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!field.accept.split(',').includes(ext)) throw new Error('请选择支持的文件格式。')
  const limit = Number(form.dataset.maxMb)
  if (!file.size || file.size > limit * 1024 * 1024) throw new Error(`请选择非空且不超过 ${limit} MB 的文件。`)
  const data_base64 = await new Promise((resolve,reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.onerror = () => reject(new Error('读取文件失败，请重新选择。'))
    reader.readAsDataURL(file)
  })
  if (!form.isConnected) return
  await api('/wecom/media/upload',{ filename:file.name, content_type:file.type || 'application/octet-stream', data_base64 })
  if (form.isConnected) {
    toast('已上传，可在最近上传中使用。')
    await load()
  }
}

async function submit(form) {
  const name = form.dataset.form
  if (name === 'upload') return uploadFile(form)
  const data = Object.fromEntries([...new FormData(form)].map(([k,v]) => [k,k === 'password' ? v : v.trim()]))
  if (name === 'login') return enter(await api('/auth/login',{ ...data, login_channel:compact ? 'wechat_h5' : 'web' }))
  if (name === 'chat') return ask(data.query)
  for (const [k,v] of Object.entries(data)) {
    if (!v && k !== 'approval_comment') delete data[k]
    else if (['score','student_id','satisfaction'].includes(k)) data[k] = Number(v)
  }
  if (name === 'create') data.idempotency_key = form.dataset.key
  const row = record(form.dataset.id)
  const request = mutation(name,name === 'confirm' ? reviewPreview : data,row,s.kind)
  if (['create','resolved'].includes(name) && !form.querySelector('.preview')) {
    const fields = [...form.querySelectorAll('label.field')].map(label => {
      const field = label.control
      return [label.firstElementChild.textContent,field.selectedOptions?.[0]?.text || field.value]
    })
    const footer = form.querySelector('footer')
    footer.insertAdjacentHTML('beforebegin',`<section class="preview"><strong>请核对以下信息</strong>${info(fields)}</section>`)
    const button = footer.querySelector('.primary')
    button.dataset.label = button.textContent
    button.textContent = '确认提交'
    form.querySelector('.preview').scrollIntoView({block:'start'})
    return
  }
  const response = await api(...request)
  if (name === 'edit' || name === 'approve') {
    reviewPreview = { ...data, preview_token:response.preview_token }
    return open(...reviewConfirm(row,data,s.kind))
  }
  close()
  resetFilters()
  toast(name === 'create' ? '已提交，可查看详情。' : '已更新记录。')
  await load(name === 'create' && s.kind === 'feedback' ? response.id : 0)
}

async function run(button, task) {
  if (button.disabled) return
  const form = button.closest('form')
  const active = document.activeElement === button
  const keyboard = button.matches(':focus-visible')
  if (!['filter','day','sort','today','prev','next','clear-day','clear-filters'].includes(button.dataset.action)) {
    button.disabled = true
  }
  button.setAttribute('aria-busy','true')
  try { await task() }
  catch (e) {
    if (form?.isConnected && dialog.open && form.querySelector('footer')) {
      let error = form.querySelector('.form-error')
      if (!error) {
        error = document.createElement('p')
        error.className = 'form-error'
        error.setAttribute('role','alert')
        form.querySelector('footer').before(error)
      }
      error.textContent = e.message
      error.scrollIntoView({block:'nearest'})
    } else toast(e.message)
  } finally {
    button.disabled = false
    button.removeAttribute('aria-busy')
    if (active && keyboard && document.activeElement === document.body && button.isConnected) button.focus({preventScroll:true})
  }
}
document.addEventListener('click', e => {
  if (e.target.closest('.skip')) {
    e.preventDefault()
    $('#content')?.focus()
    return
  }
  if (e.target.closest('#sidebar [aria-current]')) document.body.classList.remove('nav-open')
  const button = e.target.closest('[data-action]')
  document.querySelectorAll('.mp-nav > div > div').forEach(node => {
    if (node.id !== button?.dataset.value) node.hidden = true
  })
  if (button) run(button,() => click(button))
})
document.addEventListener('submit', e => {
  e.preventDefault()
  run(e.submitter || e.target.querySelector('button.primary'),() => submit(e.target))
})
document.addEventListener('change', e => {
  const code = e.target.dataset.connector
  if (code) run(e.target,async () => {
    try {
      await api('/integration/connectors/' + encodeURIComponent(code),{ sim_behavior:e.target.value },'PATCH')
      toast('通道模拟设置已更新。')
    } finally { await load() }
  })
})
document.addEventListener('input', e => {
  if (e.target.name === 'search') { s.query = e.target.value; updateResults() }
  const preview = e.target.form?.querySelector('.preview')
  if (preview) {
    preview.remove()
    const button = e.target.form.querySelector('footer .primary')
    button.textContent = button.dataset.label
  }
  e.target.form?.querySelector('.form-error')?.remove()
  if (e.target.name === 'content' && $('#summary')) $('#summary').replaceChildren()
})
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !dialog.open && document.body.classList.contains('nav-open')) {
    document.body.classList.remove('nav-open')
    $('.hamburger')?.focus()
  }
})
dialog.addEventListener('cancel', close)
window.addEventListener('hashchange', () => navigate(hashTarget()))
window.addEventListener('focus', async () => {
  if (!s.user || dialog.open || document.hidden) return
  try {
    const notes = await api('/notifications')
    if (notes[0]?.id === s.notes[0]?.id) return
    s.notes = notes
    if (s.page === 'inbox') render(inbox(s))
    if ($('.bell') && !$('.bell i') && notes.length) $('.bell').insertAdjacentHTML('beforeend','<i></i>')
  } catch (e) { toast(e.message) }
})

async function start() {
  try {
    if (params.has('ticket') || params.has('attach')) {
      const url = new URL(location.href)
      url.searchParams.delete('ticket')
      url.searchParams.delete('attach')
      history.replaceState(history.state,'',url)
    }
    if (params.has('ticket')) {
      const ticket = params.get('ticket')
      params.delete('ticket')
      let user
      try {
        user = await api(bridge,{ ticket })
      } catch {
        params.delete('attach')
        throw new Error('免密登录失败，票据可能已过期。请重新打开企微卡片或手动登录。')
      }
      initialTarget = user.view || initialTarget
      return await enter(user)
    }
    if (s.token) return await enter(await api('/auth/me'),false)
    s.demoEnabled = (await api('/auth/options')).demo_enabled
    if (s.demoEnabled) await enter(await api('/demo/switch-role',{ role_code:'student' }),false)
    else logout()
  } catch (e) {
    logout()
    toast(e.message)
  }
}
start()
