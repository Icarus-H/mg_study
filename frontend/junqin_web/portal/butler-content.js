import { safeText } from './storage.js'

export function element(tag, cls = '', text) {
  const el = document.createElement(tag)
  if (cls) el.className = cls
  if (text != null) el.textContent = text
  return el
}

// 文本和卡片走同一脱敏出口，绝不序列化原始对象或心理分析字段。
export function display(value) {
  if (!['string', 'number'].includes(typeof value)) return ''
  const text = safeText(value)
  const privateData = /(?:emotion|mood|sentiment|risk)[_ -]?(?:label|score|level|tag)|情绪(?:标签|分数|评分)|风险(?:级别|评级)|预警等级|(?:token|secret|api[_-]?key)\s*[:=]|traceback \(most recent call last\)/i
  return privateData.test(text) ? '' : text
}

function inline(el, text) {
  const pattern = /`([^`\n]+)`|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*|_([^_\n]+)_|\[([^\]\n]+)\]\(([^()\s]+)\)/g
  let last = 0
  for (const match of text.matchAll(pattern)) {
    const [raw, code, strong, italic, emphasis, title, href] = match
    el.append(text.slice(last, match.index))
    if (href) {
      const local = href.startsWith('#')
      let external
      if (/^https?:\/\//i.test(href)) {
        try { external = new URL(href) } catch { /* 非法地址只显示文字 */ }
      }
      if (local || (external && !external.username && !external.password)) {
        const a = element('a', '', title)
        a.href = href
        if (!local) {
          a.target = '_blank'
          a.rel = 'noopener noreferrer'
        }
        el.append(a)
      } else el.append(title)
    } else el.append(element(code ? 'code' : strong ? 'strong' : 'em', '', code || strong || italic || emphasis))
    last = match.index + raw.length
  }
  el.append(text.slice(last))
}

const cells = line => line.trim().replace(/^\||\|$/g, '').split('|').map(s => s.trim())
const listItem = /^\s*(?:(\d+)[.)]|[-*+])\s+(.+)$/
export function renderMarkdown(text) {
  const root = element('div', 'bt-prose')
  const lines = text.replace(/\r\n?/g, '\n').split('\n')
  let paragraph, list
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const item = line.match(listItem)
    if (/^\s*```/.test(line)) {
      const block = []
      while (++i < lines.length && !/^\s*```\s*$/.test(lines[i])) block.push(lines[i])
      const pre = element('pre')
      pre.append(element('code', '', block.join('\n')))
      root.append(pre)
    } else if (line.includes('|') && lines[i+1]?.includes('|') &&
        cells(lines[i+1]).every(v => /^:?-{3,}:?$/.test(v))) {
      const wrap = element('div', 'bt-table')
      const table = element('table')
      const addRow = (row, tag) => {
        const tr = element('tr')
        for (const value of cells(row)) {
          const cell = element(tag)
          inline(cell, value)
          tr.append(cell)
        }
        table.append(tr)
      }
      addRow(line, 'th')
      i++
      while (lines[i+1]?.includes('|')) addRow(lines[++i], 'td')
      wrap.append(table)
      root.append(wrap)
    } else if (item) {
      const type = item[1] ? 'ol' : 'ul'
      if (list?.localName !== type) {
        list = element(type)
        root.append(list)
      }
      const li = element('li')
      inline(li, item[2])
      list.append(li)
      paragraph = null
      continue
    } else if (line.trim()) {
      if (!paragraph) {
        paragraph = element('p')
        root.append(paragraph)
      } else paragraph.append(element('br'))
      inline(paragraph, line)
      list = null
      continue
    }
    paragraph = list = null
  }
  return root
}

export function actionRoute(url) {
  const match = typeof url === 'string' && /^(?:\/qimei\/\?view=|#student\/)(academic|progress|leave|feedback|scores)$/.exec(url)
  return match ? '#student/' + match[1] : null
}

const values = value => Array.isArray(value) ? value : value == null ? [] : [value]
function card(parent, key, fields, sources, label) {
  const rows = sources.flatMap(values).map(item => {
    if (!item || typeof item !== 'object') return display(item)
    return [...new Set(fields.map(f => display(item[f])).filter(Boolean))].join(' · ')
  }).filter(Boolean)
  if (!rows.length) return
  const box = element('div', 'bt-card bt-' + key)
  const list = element(key === 'progress' ? 'ol' : 'ul')
  for (const row of new Set(rows)) list.append(element('li', '', row))
  box.append(label(key), list)
  parent.append(box)
}

export function renderCards(parent, msg, { pages, label, control, fill, t }) {
  const { intent = '', data = {} } = msg
  const care = /psych|emotion|handover|emergency/.test(intent) || msg.notice || data?.notice
  const links = new Set()
  const prompts = new Set()
  if (care || msg.suggestions?.length || data?.suggestions?.length || msg.resources?.length || data?.resources?.length) {
    card(parent, 'care', ['title', 'name', 'desc', 'description', 'text', 'content'],
      [msg.suggestions?.length ? msg.suggestions : data?.suggestions,
        msg.resources?.length ? msg.resources : data?.resources, msg.notice || data?.notice], label)
  }
  function business(d, kind) {
    if (!d) return
    const progress = /progress|application/.test(kind) || d.items?.some?.(v => v?.stage_label || v?.target_school || v?.stage)
    card(parent, 'progress', ['target_school', 'target_major', 'school', 'name', 'title', 'stage_label',
      'stage', 'status_label', 'status', 'progress_detail', 'deadline'],
      [d.progress, d.applications, d.stages, progress ? d.items : null], label)
    card(parent, 'schedule', ['title', 'name', 'exam_name', 'deadline', 'exam_date', 'date', 'time',
      'local_time', 'timezone', 'due_date', 'status_label'],
      [d.deadlines, d.tasks, d.reminders, d.events, /academic|exam|reminder/.test(kind) ? d.items : null], label)
    card(parent, 'materials', ['name', 'title', 'status_label', 'status', 'deadline'], [d.materials], label)
    card(parent, 'document', ['title', 'name', 'preview', 'content', 'text'], [d.document], label)
    card(parent, 'fees', ['name', 'title', 'item', 'amount', 'currency', 'due_date'], [d.fees, d.charges], label)
    card(parent, 'forum', ['title', 'nickname', 'summary', 'country'], [d.forum_recommendations], label)
  }
  if (!care) {
    business(data, intent)
    for (const kind of ['academic_query', 'progress_query']) business(data?.queries?.[kind], kind)
    const routes = { leave_request: 'leave', feedback_submit: 'feedback', score_query: 'scores',
      scores: 'scores', progress_query: 'progress', academic_query: 'academic' }
    if (Object.hasOwn(routes, intent)) links.add(routes[intent])
    // 齐镁部分回复只有文字，尤其是成绩查询和正式办理渠道。
    const query = msg.question || ''
    if (/成绩|绩点|分数|\b(grades?|scores?|gpa)\b/i.test(query)) links.add('scores')
    if (/请假|销假|\bleave request\b/i.test(query)) links.add('leave')
    if (/投诉|\bcomplaint\b/i.test(query)) links.add('feedback')
    for (const action of values(msg.actions)) {
      const route = actionRoute(action?.url)
      if (route) links.add(route.split('/')[1])
      else if (/^\/qimei\/\?view=(life|upsell)$/.test(action?.url)) prompts.add(action.url.split('=')[1])
    }
  }
  const actions = element('div', 'bt-links')
  for (const key of links) {
    if (!pages.includes(key)) continue
    const a = label(key, 'a')
    a.href = '#student/' + key
    actions.append(a)
  }
  for (const key of prompts) actions.append(control(key, () => fill(t()[key])))
  if (actions.childElementCount) parent.append(actions)
}
