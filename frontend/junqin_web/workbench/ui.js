export function el(tag, className = '', ...children) {
  const node = document.createElement(tag)
  if (className) node.className = className
  for (const child of children) {
    if (child != null && child !== false) node.append(child)
  }
  return node
}

export function button(text, onclick, action = '', className = '') {
  const node = el('button', className, text)
  node.type = 'button'
  if (action) node.dataset.action = action
  if (onclick) node.addEventListener('click', onclick)
  return node
}

export const field = (label, control) => el('label', 'field', label, control)
export const stamp = date => date ? String(date).replace('T', ' ').slice(0, 16) : '—'
export const mask = text => String(text ?? '')

export function ledger(headers, rows) {
  const header = el('tr')
  for (const label of headers) {
    const th = el('th', '', label)
    th.scope = 'col'
    header.append(th)
  }
  const body = el('tbody')
  for (const row of rows) {
    const tr = el('tr')
    row.forEach((value, index) => {
      const td = el('td', '', value === '' || value == null ? '—' : value)
      td.dataset.label = headers[index]
      tr.append(td)
    })
    body.append(tr)
  }
  return el('table', 'ledger', el('thead', '', header), body)
}

export async function load(container, render, signal) {
  const busy = el('p', 'muted', '正在读取…')
  busy.role = 'status'
  container.replaceChildren(busy)
  try {
    const content = await render()
    if (!signal.aborted && busy.parentNode === container) container.replaceChildren(content)
  } catch (error) {
    if (signal.aborted || busy.parentNode !== container) return
    const reason = el('p', 'danger', error.status ? error.message : '读取失败，请检查网络或服务状态。')
    reason.role = 'alert'
    container.replaceChildren(el('div', 'row', reason,
      button('重新加载', () => load(container, render, signal))))
  }
}
