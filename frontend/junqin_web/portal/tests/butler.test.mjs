import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { api } from '../api.js'
import { createVoice, locales } from '../voice.js'

afterEach(() => {
  delete globalThis.window
  delete globalThis.location
})

function voiceFixture({ secure = true, engine = 'SpeechRecognition' } = {}) {
  const instances = []
  class Recognition {
    start() { instances.push(this) }
    stop() { this.stopped = true }
    abort() { this.aborted = true }
    speak(...words) { this.onresult({ results: words.map(transcript => [{ transcript }]) }) }
  }
  globalThis.window = Object.assign(new EventTarget(), { isSecureContext: secure, [engine]: Recognition })
  const controller = new AbortController()
  const states = []
  let draft = '原稿'
  const voice = createVoice({
    language: 'zh', signal: controller.signal,
    onChange(state, text) {
      states.push(state)
      if (text !== undefined) draft = text
    }
  })
  return { voice, controller, instances, states, get draft() { return draft } }
}

test('语音只在主动开始后工作，临时结果替换，停止后保留文字', () => {
  const f = voiceFixture()
  assert.equal(f.voice.state, 'idle')
  assert.equal(f.instances.length, 0)
  f.voice.start(f.draft)
  f.voice.start('重复点击')
  assert.equal(f.instances.length, 1)
  const [current] = f.instances
  assert.equal(current.lang, 'zh-CN')
  assert.ok(current.interimResults)
  current.onstart()
  current.speak('请')
  current.speak('请问', '考试时间')
  f.voice.stop()
  assert.ok(current.stopped)
  current.onend()
  current.speak('过期文本')
  assert.equal(f.draft, '原稿请问考试时间')
  assert.deepEqual(f.states, ['requesting', 'listening', 'recognizing', 'recognizing', 'done'])
})

test('取消恢复原稿，切换语言、页面隐藏和销毁不会后台监听', () => {
  const f = voiceFixture({ engine: 'webkitSpeechRecognition' })
  f.voice.start(f.draft)
  f.instances[0].speak('临时')
  f.voice.cancel()
  assert.ok(f.instances[0].aborted)
  assert.equal(f.draft, '原稿')
  f.voice.start(f.draft)
  f.instances[1].speak('保留')
  f.voice.setLanguage('pt')
  assert.ok(f.instances[1].aborted)
  assert.equal(f.voice.state, 'idle')
  f.voice.start(f.draft)
  assert.equal(f.instances[2].lang, 'pt-PT')
  f.instances[0].speak('过期回调')
  assert.equal(f.draft, '原稿保留')
  window.dispatchEvent(new Event('pagehide'))
  assert.ok(f.instances[2].stopped)
  f.voice.start(f.draft)
  f.controller.abort()
  assert.ok(f.instances[3].aborted)
  f.voice.start(f.draft)
  assert.equal(f.instances.length, 4)
})

test('语音自然结束、无声和拒绝授权均产生可重试的终态', () => {
  const { voice, instances } = voiceFixture()
  for (const [error, expected] of [['no-speech', 'no_speech'], ['not-allowed', 'denied'],
    ['service-not-allowed', 'denied'], ['network', 'unsupported'], ['', 'done']]) {
    voice.start()
    const session = instances.at(-1)
    session.onstart()
    if (error) session.onerror({ error })
    else session.speak('完成')
    session.onend()
    assert.equal(voice.state, expected)
  }
})

test('语音映射覆盖十种语言，非安全上下文和无 API 时不启动识别', () => {
  assert.deepEqual(locales, {
    zh: 'zh-CN', en: 'en-US', de: 'de-DE', fr: 'fr-FR', ja: 'ja-JP',
    ko: 'ko-KR', es: 'es-ES', it: 'it-IT', pt: 'pt-PT', ru: 'ru-RU'
  })
  for (const options of [{ secure: false }, { engine: 'absent' }]) {
    const f = voiceFixture(options)
    f.voice.start(f.draft)
    assert.equal(f.voice.state, 'unsupported')
    assert.deepEqual(f.instances, [])
  }
})

test('齐镁学生接口按方法和路径校验，始终同源且禁止重定向、缓存', async t => {
  globalThis.location = { origin: 'https://example.test' }
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({ code: 0, data: [] }))
  const routes = {
    GET: ['academic/deadlines', 'progress', 'chat/language?language=en', 'chat/popular-questions',
      'chat/sessions', 'chat/sessions/12/messages', 'chat/memories?status=all', 'chat/handovers'],
    POST: ['chat/messages', 'chat/feedback', 'chat/memories/3/confirm', 'chat/memories/3/correct', 'chat/memories/3/reject'],
    DELETE: ['chat/memories', 'chat/memories/3']
  }
  for (const [method, paths] of Object.entries(routes)) {
    for (const path of paths) {
      const options = method === 'GET' ? {} : method === 'POST' ? { body: {} } : { method }
      await api('/api/qimei/' + path, { ...options, token: 'test-session' })
      const [url, req] = fetch.mock.calls.at(-1).arguments
      assert.equal(url.origin, location.origin)
      assert.equal(req.method, method)
      assert.equal(req.headers['X-Session-Token'], 'test-session')
      assert.equal(req.cache, 'no-store')
      assert.equal(req.redirect, 'error')
    }
  }
  const count = fetch.mock.callCount()
  for (const [path, method] of [
    ['https://other.test/api/qimei/chat/sessions', 'GET'], ['/api/qimei/chat/messages', 'GET'],
    ['/api/qimei/chat/memories/12/confirm', 'DELETE'], ['/api/qimei/chat/ops', 'GET'],
    ['/api/qimei/chat/dify/bindings', 'POST'], ['/api/qimei/chat/sessions/-1/messages', 'GET'],
    ['/api/qimei/chat/sessions/1/messages/', 'GET'], ['/api/qimei/chat/language', 'PATCH'],
    ['/api/qimei/chat/memories', 'POST'], ['/api/qimei/progress', 'DELETE']
  ]) await assert.rejects(api(path, { method }), /接口地址无效/)
  assert.equal(fetch.mock.callCount(), count)
})

test('错误只带状态和简短业务提示，过滤敏感字段', async t => {
  globalThis.location = { origin: 'https://example.test' }
  const business = '会话已关闭，请新建会话'
  let message
  t.mock.method(globalThis, 'fetch', async () => Response.json({ code: 4001, message }, { status: 409 }))
  for (message of [business, '错误 token', 'Secret', 'stack', '凭证信息', { detail: '内部详情' }]) {
    await assert.rejects(api('/api/qimei/chat/messages', { method: 'POST' }), error => {
      assert.deepEqual({ ...error }, { status: 409, code: 4001, reason: message === business ? business : '' })
      return true
    })
  }
})

import { timeGroup, questions, needsReplacement } from '../butler.js'
import { actionRoute, renderCards, renderMarkdown, element, display } from '../butler-content.js'
import { labels } from '../butler-labels.js'

// 最小 DOM 只支持显式创建节点与追加文本，禁止退回 HTML 字符串拼接。
class TestNode {
  constructor(tag) {
    this.localName = tag
    this.nodes = []
  }
  set innerHTML(_) { assert.fail('禁止写入 HTML') }
  set textContent(text) { this.nodes = [text] }
  get textContent() { return this.nodes.map(n => n.textContent ?? n).join('') }
  get childElementCount() { return this.nodes.filter(n => n instanceof TestNode).length }
  append(...nodes) { this.nodes.push(...nodes) }
  find(tag) {
    return this.nodes.filter(n => n instanceof TestNode)
      .flatMap(n => [...(n.localName === tag ? [n] : []), ...n.find(tag)])
  }
}
globalThis.document = { createElement: tag => new TestNode(tag) }

test('Markdown 段落、行内样式、列表、表格、代码块及安全链接', () => {
  const md = renderMarkdown([
    '欢迎 **同学** *你好* `print`', '', '1. 有序', '2. 第二项', '- 无序', '',
    '| 学校 | 时间 |', '| --- | :---: |', '| A | 明天 |', '',
    '```html', '<b>原文</b>', '```', '[网页](https://example.test/) [本页](#student) [资料](http://example.test)'
  ].join('\n'))
  for (const tag of ['strong','em','ol','ul','table','pre']) assert.equal(md.find(tag).length, 1, tag)
  assert.equal(md.find('p').length, 2)
  assert.equal(md.find('li').length, 3)
  assert.equal(md.find('td').length, 2)
  assert.equal(md.find('code')[1].textContent, '<b>原文</b>')
  assert.equal(md.find('b').length, 0)
  const [a, local, b] = md.find('a')
  assert.equal(a.target, '_blank')
  assert.equal(b.rel, 'noopener noreferrer')
  assert.equal(local.href, '#student')
  assert.equal(local.target, undefined)
})

test('HTML、事件属性及非 HTTP 链接无法产生可执行节点', () => {
  const md = renderMarkdown('<script>alert(1)</script> <img src=x onerror=alert(1)> [x](javascript:alert(1)) [x](data:text/html,x) [x](//example.test)')
  for (const tag of ['script','img','a']) assert.equal(md.find(tag).length, 0)
  assert.ok(md.textContent.includes('<script>'))
  assert.equal(md.find('p')[0].onerror, undefined)
})

test('动作仅允许五个站内台账，未知和跨域地址不跳转', () => {
  for (const page of ['leave','feedback','scores','academic','progress']) {
    assert.equal(actionRoute('/qimei/?view=' + page), '#student/' + page)
  }
  for (const url of ['javascript:x','/qimei/?view=life','/qimei/?view=upsell','/qimei/?view=ops',
    '/qimei/?view=leave&next=evil','https://example.test/qimei/?view=academic','#student/unknown']) {
    assert.equal(actionRoute(url), null)
  }
})

test('卡片按字段和权限展示，关怀不泄露标签或评分', () => {
  const parent = element('div')
  const ctx = { pages: ['progress'], label: (key, tag) => element(tag || 'span', '', key) }
  renderCards(parent, { intent: 'progress_query', data: { progress: [{ target_school: '学院' }],
    tasks: ['考试'], fees: [{ amount: 0 }], materials: ['护照'], document: { preview: '文书' },
    forum_recommendations: [{ title: '社区' }] }, actions: [{url:'/qimei/?view=leave'}] }, ctx)
  assert.equal(parent.find('a').length, 1)
  assert.equal(parent.find('a')[0].href, '#student/progress')
  for (const word of ['学院', '考试', '0', '护照', '文书', '社区']) assert.ok(parent.textContent.includes(word))
  const care = element('div')
  renderCards(care, { intent: 'emotion_chat', risk: { level: 'high' }, suggestions: ['休息'],
    data: { emotion_tag: '负面', emotion_score: 89, fees: ['隐藏'], resources: [{ desc: '倾听', score: 66 }] } }, ctx)
  assert.equal(care.textContent, 'care休息倾听')
  assert.ok(!display('情绪评分 98').includes('98'))
})

test('始终三个不同问题，热门主题排序，非中文不混入中文热问，替换草稿需确认', () => {
  const ui = { suggestions: ['聊聊压力','考试安排','医疗','进度'] }
  assert.deepEqual(questions(ui, ['申请进度']), ['进度','聊聊压力','考试安排'])
  assert.equal(questions({ suggestions: ['a','a'] }).length, 3)
  assert.equal(questions().length, 3)
  assert.deepEqual(questions({suggestions:['a','b','c','d']}, ['申请进度'], 'en'), ['d','a','b'])
  assert.ok(needsReplacement('原稿', '问题'))
  assert.ok(!needsReplacement('  ', '问题'))
  assert.ok(!needsReplacement('问题', '问题'))
  for (const code of Object.keys(locales)) {
    assert.deepEqual(Object.keys(labels(code)).sort(), Object.keys(labels('zh')).sort())
    assert.equal(new Set(questions({}, [], code)).size, 3)
  }
})

test('历史按本地日历分档，兼容时间字段并跨年', () => {
  const now = new Date(2026, 0, 2, 0, 2)
  assert.equal(timeGroup({ update_time:'2026-01-02 00:01:00', create_time:'2025-01-01' }, now), 'today')
  assert.equal(timeGroup({ updated_at:'2026-01-01T23:59:59' }, now), 'yesterday')
  assert.equal(timeGroup({ create_time:'2025-12-27 00:00:00' }, now), 'week')
  assert.equal(timeGroup({ create_time:'2025-12-26 23:59:00' }, now), 'earlier')
  assert.equal(timeGroup({}, now), 'earlier')
})



import { chatPath, shouldFallbackToButler, butlerRequest } from '../butler.js'
import { studentPage } from '../student.js'
import { confirmation } from '../confirmation.js'

test('正式学生默认总览，管家仅显式进入且受可见模块限制', () => {
  for (const hash of ['#student', '#student/overview', '#student/missing']) {
    assert.equal(studentPage(hash)[0], 'overview')
  }
  assert.equal(studentPage('#student/butler')[0], 'butler')
  assert.equal(studentPage('#student/butler', [['overview']], [])[0], 'overview')
})

test('管家事务优先、专项分流、开放问题走自然对话', () => {
  for (const content of ['我要请假', '查请假记录', '撤销请假 #2', '销假 #3', '我要投诉', '反馈进度', '我的成绩']) {
    assert.equal(chatPath(content), '/api/junqin/portal/chat')
  }
  for (const stage of ['collecting', 'awaiting_confirm']) {
    for (const content of ['病假', '明天上午', '去医院', '确认执行', '取消']) {
      assert.equal(chatPath(content, { pending: { stage } }), '/api/junqin/portal/chat')
    }
  }
  assert.equal(chatPath('继续', { followups: ['成绩'] }), '/api/junqin/portal/chat')
  for (const content of ['最近有点焦虑', '查询申请进度', '考试安排', '怎样租房', '转介绍', '转人工',
    '东京明天天气', '查一下天气', '3*(5+6)', '换算汇率', '我的Offer', 'DDL', '同学社区', '我不想活了']) {
    assert.equal(chatPath(content, { id: 1 }), '/api/qimei/chat/messages')
  }
  for (const content of ['你好，今天天气不错，随便聊聊吧', '去新加坡读研一般要准备哪些材料？', 'Explain this lesson', '继续']) {
    assert.equal(chatPath(content, { id: 1 }), '/api/junqin/portal/butler/chat')
  }
})

test('仅待确认卡显示操作按钮，点击与文字使用相同指令', () => {
  assert.equal(confirmation({ stage: 'collecting' }), undefined)
  for (const [action_type, title] of [['leave_create', '确认执行'], ['event_register', '确认报名']]) {
    const commands = []
    const card = confirmation({ stage: 'awaiting_confirm', action_type }, text => commands.push(text))
    for (const button of card.find('button')) {
      assert.equal(button.type, 'button')
      button.onclick()
    }
    assert.deepEqual(commands, [title, '取消'])
  }
})

test('只接续专项模板回复，保护关怀与高危响应', () => {
  for (const reply of ['没有可核实的当期资料。', '暂时没有可核实的答案', '请提供一个明确城市，以便查询当地天气。']) {
    assert.equal(shouldFallbackToButler({ reply }), true)
    for (const care of [{ intent: 'emotion_chat' }, { intent: 'psych_support' }, { risk: { level: 'high' } },
      { data: { high_risk: true } }, { notice: '请联系老师' }]) {
      assert.equal(shouldFallbackToButler({ reply, ...care }), false)
    }
  }
  assert.equal(shouldFallbackToButler({ reply: '你有两项待办' }), false)
})

test('自然对话只使用最近六轮可见问答和自己的会话编号', () => {
  const rows = Array.from({ length: 8 }, (_, i) => [
    { role: 'user', content: 'q' + i },
    { role: 'assistant', reply: 'a' + i, intent: i === 5 ? 'psych_support' : 'academic_query' }
  ]).flat()
  const request = butlerRequest('hello', 'en', { rows, id: 1, conversation: 'other', butlerConversation: 'current' })
  assert.equal(request.language, 'en')
  assert.equal(request.query, 'hello')
  assert.equal(request.conversation_id, 'current')
  assert.deepEqual(request.client_history.map(t => t.answer), ['a2', 'a3', 'a4', 'a6', 'a7'])
  assert.equal(butlerRequest('hi', 'en', { rows: [] }).conversation_id, '')
})
