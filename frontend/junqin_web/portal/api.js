// 仅匹配本站实际使用的学生与监护人操作，默认拒绝其余路由及方法。
const studentRoutes = {
  GET: [
    /^academic\/(?:deadlines(?:\/\d+)?|scores|service-records|custom-reminders|exam-applications)$/,
    /^progress(?:\/documents)?$/,
    /^chat\/(?:language|popular-questions|sessions(?:\/\d+\/messages)?|memories|handovers)$/,
    /^workspace\/(?:profile|team|applications(?:\/\d+)?|tasks|materials|email-auths|email-digests|communications|logs|guardians)$/,
    /^doc-ai\/(?:competitiveness|strategies|documents|authenticity)$/,
    /^lifecycle\/(?:overview|deliverables|offers|offer-changes|predeparture|resources)$/,
    /^fees\/(?:services|contracts|charges|satisfaction|overview)$/,
    /^psych\/(?:me\/overview|care-preferences)$/,
    /^life\/(?:countries|knowledge(?:\/\d+)?|emergency|policies|videos|interests)$/,
    /^life\/forum\/(?:countries|posts(?:\/\d+)?|private\/(?:settings|blocks|conversations|\d+\/messages|contact\/(?:post|reply)\/\d+))$/,
    /^upsell\/(?:consent|recommendations|leads|referrals|referral-program)$/,
    /^guardian\/children(?:\/\d+\/overview)?$/
  ],
  POST: [
    /^chat\/(?:messages|feedback|memories\/\d+\/(?:confirm|correct|reject))$/,
    /^academic\/(?:custom-reminders(?:\/\d+\/cancel)?|exam-applications(?:\/\d+\/(?:cancel|reschedule))?)$/,
    /^workspace\/(?:profile\/confirm|materials|email-auths|email-digests\/\d+\/ack|communications|(?:tasks|predeparture)\/\d+\/complete|guardians\/\d+\/scope)$/,
    /^progress\/documents\/\d+\/confirm$/, /^doc-ai\/authenticity\/declare$/,
    /^lifecycle\/(?:deliverables\/\d+\/(?:accept|reject)|offers\/\d+\/(?:decide|changes)|offer-changes\/\d+\/withdraw)$/,
    /^fees\/(?:contracts\/\d+\/confirm|charges\/\d+\/ack|satisfaction)$/,
    /^life\/interests\/\d+\/(?:decision|country)$/,
    /^life\/forum\/(?:posts(?:\/\d+\/replies)?|private\/(?:contact\/(?:post|reply)\/\d+|\d+\/(?:messages|read)))$/,
    /^upsell\/(?:leads|referrals(?:\/respond)?)$/
  ],
  PUT: [
    /^workspace\/(?:profile|email-auths\/\d+)$/, /^academic\/deadlines\/\d+\/(?:status|settings)$/,
    /^life\/forum\/(?:posts|private\/blocks)\/\d+$/, /^psych\/care-preferences$/, /^upsell\/consent$/
  ],
  PATCH: [/^life\/forum\/private\/settings$/],
  DELETE: [/^chat\/memories(?:\/\d+)?$/, /^life\/forum\/(?:posts|replies|private\/blocks)\/\d+$/]
}

function publicReason(path, method, status, message) {
  const leave = method === 'POST' && path.startsWith('/api/junqin/leave/') && [403, 503].includes(status)
  if (!leave && !path.startsWith('/api/qimei/')) return ''
  // 仅保留短中文业务提示，排除字段名、凭证、联系方式及异常栈。
  if (typeof message !== 'string' || !/^[\p{Script=Han}，。、！？（） ]{1,96}$/u.test(message) ||
      /密钥|令牌|口令|密码|绑定码|验证码|凭证|堆栈|跟踪|预警|风险等级/.test(message)) return ''
  return message
}

export async function api(path, { body, token, signal, method = body === undefined ? 'GET' : 'POST' } = {}) {
  const url = new URL(path, location.origin)
  const rawPath = String(path).split('?', 1)[0]
  if (!['http:', 'https:'].includes(url.protocol) || url.origin !== location.origin ||
      (rawPath !== url.pathname && rawPath !== location.origin + url.pathname) || String(path).includes('#') ||
      url.username || url.password || !Object.hasOwn(studentRoutes, method) ||
      (body !== undefined && method === 'GET') ||
      !(/^\/api\/(junqin|lvqing)\//.test(url.pathname) || (url.pathname.startsWith('/api/qimei/') &&
        studentRoutes[method].some(route => route.test(url.pathname.slice('/api/qimei/'.length)))))) {
    throw new Error('接口地址无效')
  }

  const headers = { Accept: 'application/json', 'X-Session-Token': token ?? '' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch(url, {
    method, headers, signal, redirect: 'error',
    cache: 'no-store', body: JSON.stringify(body)
  })
  const payload = await response.json().catch(() => null)
  signal?.throwIfAborted()
  if (!response.ok || payload?.code !== 0) {
    const reason = url.pathname.startsWith('/api/qimei/life/forum/') && /审核渠道尚未启用/.test(payload?.message)
      ? '社区审核渠道尚未启用，暂时无法公开发布。请稍后再试。'
      : publicReason(url.pathname, method, response.status, payload?.message)
    const code = Number.isSafeInteger(payload?.code) ? payload.code : undefined
    throw Object.assign(new Error('请求未完成'), { status: response.status, code, reason })
  }
  return payload.data
}
