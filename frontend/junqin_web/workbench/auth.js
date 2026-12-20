import { api } from './api.js'
import { resetSession, sessionSignal, sessionToken } from './storage.js'
import { button, el, field, mask } from './ui.js'

export const roles = {
  employee: '员工', team_leader: '班主任', manager: '部门经理', admin: '管理员'
}

const account = document.querySelector('#account')
const main = document.querySelector('main')
const home = account.querySelector('a')

function accept(profile, token, enter) {
  if (!Object.hasOwn(roles, profile.role_code) || !token) {
    throw Object.assign(new Error('请使用员工账号登录。'), { status: 403 })
  }
  resetSession(token)
  account.replaceChildren(
    el('span', 'identity', mask(profile.real_name), el('span', '', roles[profile.role_code])),
    button('退出', logout)
  )
  enter(profile)
}

async function logout() {
  const token = sessionToken()
  resetSession()
  history.replaceState(null, '', location.pathname)
  account.replaceChildren(home)
  main.replaceChildren('正在退出…')
  try {
    await api('/api/junqin/auth/logout', { token, method: 'POST' })
    location.replace(location.pathname)
  } catch (error) {
    location.replace(location.pathname + (error.status === 401 ? '' : '#logout-unverified'))
  }
}

export async function start(enter) {
  const token = sessionToken()
  let feedback = ''
  const ticket = new URLSearchParams(location.search).get('wecom_ticket')
  if (ticket !== null) {
    history.replaceState(null, '', location.pathname + location.hash)
    resetSession()
    const signal = sessionSignal()
    try {
      const profile = await api('/api/junqin/wecom/h5-bridge/exchange', { signal, body: { ticket } })
      if (!profile?.session_token) throw new Error()
      if (Object.hasOwn(roles, profile.role_code)) {
        if (!location.hash && profile.target_hash?.startsWith('#')) {
          history.replaceState(null, '', location.pathname + profile.target_hash)
        }
        return accept(profile, profile.session_token, enter)
      }
      feedback = '此账号请前往官网登录。'
    } catch {
      if (signal.aborted) return
      feedback = '企微免密链接已失效或已使用，请从企业微信重新打开或手动登录。'
    }
  } else if (token) {
    try {
      return accept(await api('/api/junqin/auth/me'), token, enter)
    } catch (error) {
      feedback = error.status === 403 ? '请使用员工账号登录。' : '未能恢复会话，请重新登录。'
    }
  }
  if (ticket === null && location.hash === '#logout-unverified') {
    feedback = '本机已退出，服务端撤销未确认，请联系管理员。'
    history.replaceState(null, '', location.pathname)
  }
  resetSession()
  const signal = sessionSignal()
  const image = el('img')
  image.src = '/portal/campus.svg'
  image.alt = ''
  const form = el('form', 'stack')
  const notice = el('p', 'danger', feedback)
  notice.role = 'status'
  if (ticket !== null) notice.append(home.cloneNode(true))
  const methods = el('div', 'tabs')
  const submit = el('button', 'primary', '登录工作台')
  submit.type = 'submit'
  const send = button('获取验证码', sendCode)
  let phone, secret, sms, busy = false
  const passwordTab = button('账号密码', () => mode(false))
  const smsTab = button('手机验证码', () => mode(true))
  methods.append(passwordTab, smsTab)
  const inputs = el('div', 'stack')
  form.append(methods, inputs, submit, notice)
  main.replaceChildren(el('div', 'entrance',
    el('div', 'campus', image),
    el('section', 'login', el('h1', '', '员工登录'), form)))

  function mode(useSms) {
    if (busy || sms === useSms) return
    if (sms != null) notice.replaceChildren()
    sms = useSms
    passwordTab.setAttribute('aria-pressed', !sms)
    smsTab.setAttribute('aria-pressed', sms)
    phone = Object.assign(el('input'), {
      name: sms ? 'phone' : 'username', required: true, maxLength: sms ? 11 : 64,
      type: sms ? 'tel' : 'text', autocomplete: sms ? 'tel' : 'username'
    })
    secret = Object.assign(el('input'), {
      name: sms ? 'code' : 'password', required: true, maxLength: sms ? 6 : 255,
      type: sms ? 'text' : 'password', autocomplete: sms ? 'one-time-code' : 'current-password'
    })
    if (sms) {
      phone.pattern = '1[3-9][0-9]{9}'
      secret.pattern = '[0-9]{6}'
      secret.inputMode = 'numeric'
    }
    inputs.replaceChildren(field(sms ? '手机号' : '账号', phone),
      sms ? el('div', 'code-entry', field('六位验证码', secret), send) : field('密码', secret))
  }
  mode(false)
  const demo = el('div')
  api('/api/junqin/auth/options', { signal }).catch(() => null).then(config => {
    const identities = config?.demo_identities?.workbench
    if (signal.aborted || config?.quick_login_enabled !== true || !Array.isArray(identities) || !identities.length) return
    for (const { role_code, label, hint } of identities) {
      const choice = button(el('strong', '', label), () => login({ role_code }))
      choice.append(el('small', '', hint))
      choice.disabled = busy
      demo.append(choice)
    }
    form.after(el('section', 'demo-login', el('h2', '', '测试与演示 · 快捷切换员工身份'), demo))
  })

  function pending(state) {
    busy = state
    for (const control of form.elements) control.disabled = state
    for (const control of demo.children) control.disabled = state
  }

  async function sendCode() {
    if (busy || !phone.reportValidity()) return
    pending(true)
    notice.textContent = '正在发送…'
    try {
      const data = await api('/api/junqin/auth/sms/send', { body: { phone: phone.value, scene: 'login' } })
      notice.textContent = mask(data.message)
    } catch {
      notice.textContent = '验证码服务暂不可用，请使用账号密码。'
    } finally {
      pending(false)
    }
  }

  form.addEventListener('submit', event => {
    event.preventDefault()
    login({ [phone.name]: phone.value.trim(), [secret.name]: secret.value })
  })

  async function login(credentials) {
    if (busy || signal.aborted) return
    const body = { portal_scope: 'workbench', ...credentials }
    const path = credentials.role_code ? '/api/junqin/auth/demo-login' : '/api/junqin/auth/login'
    pending(true)
    notice.textContent = '正在登录…'
    try {
      const profile = await api(path, { body, signal })
      accept(profile, profile.session_token, enter)
    } catch (error) {
      if (signal.aborted) return
      pending(false)
      if (credentials.role_code) {
        notice.textContent = '演示身份暂不可用，请重试或使用账号登录。'
        return
      }
      secret.value = ''
      if (error.status === 403) {
        notice.replaceChildren('学生和访客请在官网登录。', home.cloneNode(true))
      } else {
        notice.textContent = error.status === 401 ? '账号、密码或验证码有误，请重新填写。' : '登录失败，请检查网络和输入。'
      }
      secret.focus()
    }
  }
}
