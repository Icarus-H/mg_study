// 凭证和学生会话 ID 仅限本标签页。演示期间客服历史保留报名原句和联系方式。
const chatRoles = ['visitor', 'prospect']
const chatTTL = 24 * 60 * 60 * 1000
export const sessionToken = () => sessionStorage.getItem('portal:session')
export const setSession = token => sessionStorage.setItem('portal:session', token)
export const readLocal = key => JSON.parse(localStorage.getItem('portal:' + key))
export const saveLocal = (key, value) => localStorage.setItem('portal:' + key, JSON.stringify(value))

export function clearChat(role) {
  sessionStorage.removeItem('portal:' + role)
  sessionStorage.removeItem('portal:chat:' + role)
  if (chatRoles.includes(role)) localStorage.removeItem('portal:chat:' + role)
}

export function clearCredential() {
  sessionStorage.removeItem('portal:session')
  clearChat('student')
}

export function clearSession({ preserveProspect = false, prospectId } = {}) {
  clearCredential()
  clearChat('visitor')
  if (preserveProspect && prospectId != null) {
    try {
      if (readLocal('chat:prospect')?.userId !== prospectId) clearChat('prospect')
    } catch {
      clearChat('prospect')
    }
  } else if (!preserveProspect) clearChat('prospect')
}

export function safeText(value) {
  const text = String(value ?? '').replace(/<think\b[^>]*>[\s\S]*?(?:<\/think\s*>|$)|<\/think\s*>/gi, '').trim()
  const privateFields = /dimension[_ ]?scores?|composite_score|psych_alert|risk_level|心理.{0,6}(风险|预警|危机)|风险等级|触发词|负向标签|session_token|binding_code|password/i
  const credentials = /(?:绑定码|密码|验证码)\s*(?:[:：=是为]\s*\S|[a-z0-9_-]{3,})/i
  if (privateFields.test(text) || credentials.test(text)) {
    return '涉及隐私的信息已隐藏'
  }
  return text
}

export function customerTurn(query, answer, signup) {
  return { query: safeText(query), answer: safeText(answer) }
}

function recent(history) {
  return history.slice(-10).map(({ query, answer }) => ({
    query: safeText(query), answer: safeText(answer)
  }))
}

export function readChat(role, userId) {
  try {
    if (role === 'student') {
      const data = JSON.parse(sessionStorage.getItem('portal:student'))
      return { history: [], conversation_id: data?.conversation_id || '' }
    }
    if (!chatRoles.includes(role)) return { history: [] }
    const data = readLocal('chat:' + role)
    const age = Date.now() - data?.updatedAt
    if (Number.isFinite(data?.updatedAt) && age >= 0 && age < chatTTL &&
        Array.isArray(data.history) && data.history.every(turn =>
          typeof turn?.query === 'string' && typeof turn?.answer === 'string')) {
      // 其他标签页可能仍在使用这份记录，读取时只做隔离。
      if (role === 'prospect' && data.userId !== userId) return { history: [] }
      return { history: recent(data.history), ...(data.pending_action && { pending_action: data.pending_action }) }
    }
  } catch {
    // 损坏的记录与过期记录统一清理。
  }
  clearChat(role)
  return { history: [] }
}

export function saveChat(role, { history, conversation_id, pending_action }, userId) {
  if (role === 'student') {
    sessionStorage.setItem('portal:student', JSON.stringify({ conversation_id }))
  } else if (chatRoles.includes(role)) {
    saveLocal('chat:' + role, {
      history: recent(history), updatedAt: Date.now(), pending_action,
      userId: role === 'prospect' ? userId : undefined
    })
  }
}
