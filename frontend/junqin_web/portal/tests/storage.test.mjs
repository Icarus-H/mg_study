import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'
import { clearChat, clearSession, customerTurn, readChat, saveChat, setSession } from '../storage.js'

function memoryStorage() {
  const items = new Map()
  return {
    getItem: key => items.get(key) ?? null,
    setItem: (key, value) => items.set(key, String(value)),
    removeItem: key => items.delete(key)
  }
}

beforeEach(() => {
  for (const key of ['sessionStorage', 'localStorage']) {
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value: memoryStorage() })
  }
})

const history = Array.from({ length: 11 }, (_, i) => ({
  query: i + ' 联系 18800007019', answer: '<think>内部</think>a@example.org'
}))

test('客服仅保存最近十轮，保留联系方式并移除思考内容，按角色清除', () => {
  for (const role of ['visitor', 'prospect']) {
    saveChat(role, { history, conversation_id: 'ignored' })
    const stored = JSON.parse(localStorage.getItem('portal:chat:' + role))
    assert.deepEqual(Object.keys(stored).sort(), ['history', 'updatedAt'])
    assert.equal(stored.history.length, 10)
    assert.deepEqual(stored.history[0], { query: '1 联系 18800007019', answer: 'a@example.org' })
    assert.deepEqual(readChat(role).history, stored.history)
  }
  clearChat('visitor')
  assert.equal(localStorage.getItem('portal:chat:visitor'), null)
  assert.equal(readChat('prospect').history.length, 10)
  globalThis.sessionStorage = memoryStorage()
  assert.equal(readChat('prospect').history.length, 10)
})

test('满 24 小时、JSON 损坏或结构异常时清除记录', t => {
  const key = 'portal:chat:visitor'
  const updatedAt = Date.now()
  let now = updatedAt + 24 * 60 * 60 * 1000 - 1
  t.mock.method(Date, 'now', () => now)
  localStorage.setItem(key, JSON.stringify({ updatedAt, history }))
  assert.equal(readChat('visitor').history.length, 10)
  now++
  for (const value of [localStorage.getItem(key), '{', JSON.stringify({ updatedAt: now, history: [null] })]) {
    localStorage.setItem(key, value)
    assert.deepEqual(readChat('visitor').history, [])
    assert.equal(localStorage.getItem(key), null)
  }
})

test('学生只在当前标签保留会话 ID，退出清理凭证、新旧历史', () => {
  setSession('test-session')
  saveChat('student', { history, conversation_id: 'student-id' })
  assert.equal(localStorage.getItem('portal:chat:student'), null)
  assert.deepEqual(readChat('student'), { history: [], conversation_id: 'student-id' })
  for (const role of ['visitor', 'prospect']) {
    saveChat(role, { history })
    sessionStorage.setItem('portal:' + role, 'legacy')
  }
  clearSession()
  for (const role of ['visitor', 'prospect', 'student', 'session']) {
    assert.equal(sessionStorage.getItem('portal:' + role), null)
    assert.equal(localStorage.getItem('portal:chat:' + role), null)
  }
})


test('报名原句和单独发送的姓名保留在客服历史中，后端已掩码的回执保持原样', () => {
  const query = '选1，我叫测试访客，手机号13800001234'
  const turns = [
    customerTurn(query, '联系方式：138****1234', true),
    customerTurn('测试访客', '请提供手机号或邮箱', true),
    customerTurn('学费多少', '请说明项目', false)
  ]
  for (const role of ['visitor', 'prospect']) {
    saveChat(role, { history: turns })
    const saved = readChat(role).history
    assert.deepEqual(saved.map(t => t.query), [query, '测试访客', '学费多少'])
    assert.equal(saved[0].answer, '联系方式：138****1234')
  }
})

test('演示时保留证件号、国际电话和座机，报名问答仍过滤思考内容', () => {
  const query = '测试访客 00000000000000000X'
  const answer = '+1 (202) 555-0100 或 010-00000000'
  assert.deepEqual(customerTurn('<think>内部</think>' + query, answer + '<think>内部', true), { query, answer })
})

test('报名问题和回答仍隐藏双不可见字段及凭证', () => {
  const hidden = '涉及隐私的信息已隐藏'
  for (const text of [
    'psych_alert', 'composite_score', 'dimension_scores', 'risk_level', '心理风险', '心理预警',
    '风险等级', '触发词', '负向标签', 'session_token', 'binding_code', 'password',
    '绑定码：示例', '密码是示例', '验证码=示例'
  ]) {
    assert.deepEqual(customerTurn(text, text, true), { query: hidden, answer: hidden })
  }
})

test('报名卡随访客记忆到期，换身份和新对话均清除', t => {
  let now = Date.now()
  t.mock.method(Date, 'now', () => now)
  const pending_action = { stage: 'collecting', action_type: 'event_register', payload: { revision: 'example' } }
  for (const role of ['visitor', 'prospect']) {
    saveChat(role, { history, pending_action })
    globalThis.sessionStorage = memoryStorage()
    assert.equal(readChat(role).history.length, 10)
    assert.deepEqual(readChat(role).pending_action, pending_action)
    now += 86400000
    assert.deepEqual(readChat(role).history, [])
    assert.equal(readChat(role).pending_action, undefined)
    for (const clear of [clearChat, clearSession]) {
      saveChat(role, { history, pending_action })
      if (clear === clearSession) clearSession()
      else clearChat(role)
      assert.deepEqual(readChat(role), { history: [] })
    }
  }
})

test('潜客重新登录仅保留同一账号的历史和待确认卡', () => {
  const pending_action = { stage: 'awaiting_confirm' }
  saveChat('prospect', { history, pending_action }, 17)
  globalThis.sessionStorage = memoryStorage()
  saveChat('visitor', { history })
  clearSession({ preserveProspect: true, prospectId: 17 })
  assert.equal(readChat('visitor').history.length, 0)
  const restored = readChat('prospect', 17)
  assert.equal(restored.history.length, 10)
  assert.deepEqual(restored.pending_action, pending_action)
  delete restored.pending_action
  saveChat('prospect', restored, 17)
  assert.deepEqual(readChat('prospect', 17), restored)
  assert.deepEqual(readChat('prospect', 18), { history: [] })
  assert.deepEqual(readChat('prospect', 17), restored)
  clearSession({ preserveProspect: true, prospectId: 18 })
  assert.deepEqual(readChat('prospect', 18), { history: [] })
  assert.deepEqual(readChat('prospect', 17), { history: [] })
  saveChat('prospect', { history }, 18)
  clearSession()
  assert.equal(localStorage.getItem('portal:chat:prospect'), null)
})
