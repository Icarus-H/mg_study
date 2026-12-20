function node(tag, text = '', className = '') {
  const element = document.createElement(tag)
  element.textContent = text
  if (className) element.className = className
  return element
}

function button(label, action, style) {
  const control = node('button', label, style)
  control.type = 'button'
  control.onclick = action
  return control
}

function modes(options, selected, choose) {
  const row = node('div', '', 'switch')
  for (const [key, label] of Object.entries(options)) {
    const control = button(label, () => {
      if (key !== selected) choose(key)
    })
    control.setAttribute('aria-pressed', String(key === selected))
    row.append(control)
  }
  return row
}

function field(form, label, name, options) {
  const wrapper = node('label', label)
  const input = node('input')
  Object.assign(input, {name, required: true, autocomplete: 'off', ...options})
  wrapper.append(input)
  form.append(wrapper)
  return input
}

function phoneField(form, label = '手机号') {
  return field(form, label, 'phone', {
    type: 'tel', inputMode: 'tel', pattern: '1[3-9][0-9]{9}', maxLength: 11,
    placeholder: '11 位手机号码',
  })
}

function values(form) {
  const body = Object.fromEntries(new FormData(form))
  for (const key in body) {
    if (key !== 'password') body[key] = body[key].trim()
  }
  if (!body.username) delete body.username
  return body
}

// 预览期间保留原输入控件，不另存密码或绑定码。确认只能通过独立按钮触发。
function bindForm(form, {signal, label, review, confirmLabel, send, failure}) {
  const message = node('div', '', 'error')
  message.setAttribute('role', 'alert')
  const preview = node('div', '', 'notice')
  preview.setAttribute('aria-live', 'polite')
  const actions = node('div', '', 'actions')
  const submit = node('button', label, 'primary')
  submit.type = 'submit'
  actions.append(submit)
  form.append(message, preview, actions)
  let busy = false

  function lock(locked) {
    for (const input of form.querySelectorAll('input')) input.readOnly = locked
    const scope = review ? form : form.closest('dialog') || form
    for (const control of scope.querySelectorAll('button')) control.disabled = locked
  }

  function edit() {
    preview.replaceChildren()
    actions.replaceChildren(submit)
    lock(false)
  }

  async function run(confirm, demo) {
    if (busy || signal.aborted) return
    busy = true
    message.replaceChildren()
    lock(true)
    try {
      if (demo) {
        await demo()
        return
      }
      const body = values(form)
      if (review && !confirm) {
        const summary = await review(body)
        if (signal.aborted || !form.isConnected) return
        const approve = button(confirmLabel, () => run(true), 'primary')
        preview.replaceChildren(summary)
        actions.replaceChildren(approve, button('取消预览', () => {
          edit()
          form.querySelector('input').focus()
        }, 'secondary'))
        approve.focus()
      } else {
        await send(body)
      }
    } catch (error) {
      if (signal.aborted || !form.isConnected) return
      edit()
      if (demo) message.textContent = '演示身份暂不可用，请重试或使用账号登录。'
      else failure(error, message)
    } finally {
      busy = false
    }
  }

  form.oninput = form.onchange = () => {
    message.replaceChildren()
    if (!busy && !submit.isConnected) edit()
  }
  form.onsubmit = event => {
    event.preventDefault()
    if (submit.isConnected) run(false)
  }
  return {message, runDemo: action => run(false, action)}
}

export function createIdentity({api, safeText, accept, expire, enter}) {
  const dialog = document.querySelector('#auth')
  const panel = document.querySelector('#account')
  let loginRequest
  let activation
  let optionsRequest

  function options() {
    return optionsRequest ??= api('/api/junqin/auth/options').catch(() => null)
  }

  async function showDemo(signal, runDemo) {
    const config = await options()
    const identities = config?.demo_identities?.portal
    if (signal.aborted || config?.quick_login_enabled !== true || !Array.isArray(identities) || !identities.length) return
    const section = node('section', '', 'demo-login')
    const grid = node('div')
    for (const {role_code, label, hint} of identities) {
      const choice = button('', () => runDemo(async () => {
        const body = {role_code, portal_scope: 'portal'}
        const data = await api('/api/junqin/auth/demo-login', {body, signal})
        if (!signal.aborted) await accept(data)
      }))
      choice.disabled = dialog.querySelector('.close').disabled
      choice.append(node('strong', label), node('small', hint))
      grid.append(choice)
    }
    const link = node('a', '教职工请前往员工工作台 →')
    link.href = '/workbench/'
    section.append(node('h3', '测试与演示 · 一键登录'), grid, link)
    dialog.append(section)
  }

  function closeLogin() {
    loginRequest?.abort()
    dialog.replaceChildren()
    dialog.close()
  }
  dialog.oncancel = closeLogin

  function login(scene = 'login', method = 'password') {
    loginRequest?.abort()
    loginRequest = new AbortController()
    const {signal} = loginRequest
    const registering = scene === 'register'
    const sms = method === 'sms'
    const title = node('h2', registering ? '注册镁学账号' : '登录镁学')
    title.id = 'auth-title'
    dialog.setAttribute('aria-labelledby', title.id)
    const close = button('×', closeLogin, 'close')
    close.setAttribute('aria-label', '关闭')
    const form = node('form')
    form.autocomplete = 'off'
    dialog.replaceChildren(close, title, form)
    form.append(modes({login: '登录', register: '注册'}, scene, next => login(next)))
    form.append(modes({password: '账号密码', sms: '短信验证码'}, method, next => login(scene, next)))
    if (registering) field(form, '姓名', 'real_name', {maxLength: 64})
    if (registering || !sms) {
      field(form, registering ? '用户名（选填）' : '用户名', 'username', {
        required: !registering, maxLength: 64,
      })
    }
    const phone = (registering || sms) && phoneField(form)
    if (sms) {
      const code = field(form, '验证码', 'code', {
        type: 'password', inputMode: 'numeric', pattern: '[0-9]{6}', maxLength: 6,
        placeholder: '6 位数字',
      })
      const request = button('获取验证码', async () => {
        if (!phone.reportValidity()) return
        request.disabled = true
        try {
          await api('/api/junqin/auth/sms/send', {body: {phone: phone.value, scene}, signal})
          if (signal.aborted) return
          message.textContent = '请查收验证码。未收到时可以改用账号密码。'
          code.focus()
        } catch {
          if (!signal.aborted) message.textContent = '短信服务暂不可用，请切换到账号密码。'
        } finally {
          if (!phone.readOnly) request.disabled = false
        }
      }, 'secondary')
      form.append(request)
    } else {
      field(form, '密码', 'password', {
        type: 'password', minLength: registering ? 6 : 1, maxLength: 255,
        placeholder: registering ? '至少 6 个字符' : '请输入密码',
      })
    }
    const {message, runDemo} = bindForm(form, {
      signal,
      label: registering ? '核对注册信息' : '登录',
      confirmLabel: '确认注册',
      review: registering && (body => node('p',
        `为${safeText(body.real_name)}（手机号 ${safeText(body.phone)}）注册官网账号。签约后可在个人中心激活学籍。`)),
      async send(body) {
        const path = registering ? '/api/junqin/portal/register' : '/api/junqin/auth/login'
        if (!registering) body.portal_scope = 'portal'
        const data = await api(path, {body, signal})
        if (!signal.aborted) await accept(data)
      },
      failure(error, target) {
        if (!registering && error.status === 403) {
          form.reset()
          const link = node('a', '前往员工工作台')
          link.href = '/workbench/'
          target.append('教职工请到员工工作台重新登录。', link)
        } else if (error.status === 409) {
          target.textContent = '手机号或用户名已注册，请登录或更换注册信息。'
        } else if (sms) {
          target.textContent = '验证未通过，请核对验证码或改用账号密码。'
        } else if (error.status === 401) {
          target.textContent = '用户名或密码不正确，请重新输入。'
        } else {
          target.textContent = '暂时无法完成操作，请核对信息后重试。'
        }
      },
    })
    if (scene === 'login') showDemo(signal, runDemo)
    if (!dialog.open) dialog.showModal()
    form.querySelector('input').focus()
  }

  function details(profile) {
    const list = node('dl')
    const basic = profile.basic_profile ?? profile
    for (const [label, value] of [
      ['姓名', profile.real_name],
      ['手机', profile.phone],
      ['学号', basic.student_no], ['学校', basic.school], ['专业', basic.major],
      ['年级', basic.grade], ['留学国家', basic.abroad_country],
      ['班主任', basic.class_teacher_name],
    ]) {
      if (value) list.append(node('dt', label), node('dd', safeText(value)))
    }
    return list
  }

  function account(profile, token, signal, activate, prefill) {
    activation?.abort()
    const student = profile.role_code === 'student'
    panel.replaceChildren(node('h2', '个人中心'), node('h3', student ? '学籍摘要' : '个人资料'), details(profile))
    if (student && profile.can_enter_student_center === true) {
      panel.append(button('进入正式学生中心', enter, 'primary'))
    }
    if (profile.role_code !== 'prospect') return
    panel.append(node('p', '签约后，顾问会协助关联学籍。已收到绑定码或学号的同学，也可以在这里自行激活。'))
    if (!profile.capabilities?.includes('portal.activate_student')) return
    if (!activate) {
      const link = node('a', '激活学籍', 'primary')
      link.href = '#account/activate'
      panel.append(link)
      return
    }

    activation = new AbortController()
    const requestSignal = AbortSignal.any([signal, activation.signal])
    const form = node('form')
    form.autocomplete = 'off'
    panel.append(node('h3', '激活学籍'), form)
    function channel(method) {
      form.replaceChildren(modes({code: '绑定码', number: '学号和注册手机'}, method, channel))
      if (method === 'code') {
        field(form, '绑定码', 'binding_code', {type: 'password', maxLength: 32})
      } else {
        field(form, '学号', 'student_no', {maxLength: 32, value: safeText(prefill?.student_no ?? '')})
        phoneField(form, '注册手机号')
      }
      function submit(body, preview_only) {
        return api('/api/junqin/portal/activate-student', {
          token, signal: requestSignal, body: {...body, preview_only},
        })
      }
      bindForm(form, {
        signal: requestSignal, label: '预览学籍', confirmLabel: '确认激活',
        async review(body) {
          const data = await submit(body, true)
          const result = node('div')
          const preview = typeof data.preview === 'object' && data.preview ? data.preview : data
          const record = preview.student ?? preview
          result.append(node('p', '请核对学籍。确认激活后，原账号会话和临时咨询记录将清空。'),
            details({...profile, basic_profile: record.basic_profile ?? record}))
          return result
        },
        async send(body) {
          const data = await submit(body, false)
          if (!requestSignal.aborted) await accept(data)
        },
        failure(error, target) {
          if (error.status === 401) return expire()
          target.textContent = error.status === 409
            ? '学籍状态已变化，请重新登录核对。'
            : '未能核验学籍，请检查绑定码或学号和注册手机，必要时联系顾问。'
        },
      })
      form.querySelector('input').focus()
    }
    channel(prefill?.student_no ? 'number' : 'code')
  }

  function reset() {
    activation?.abort()
    closeLogin()
    panel.replaceChildren()
  }
  return {login: () => login(), account, reset, options}
}
