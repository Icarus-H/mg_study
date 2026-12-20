export function confirmation(action, submit) {
  if (action?.stage !== 'awaiting_confirm') return
  const group = document.createElement('div')
  group.className = 'chat-confirm'
  const confirm = action.action_type === 'event_register' ? '确认报名' : '确认执行'
  for (const text of [confirm, '取消']) {
    const button = document.createElement('button')
    button.type = 'button'
    button.textContent = text
    button.onclick = () => submit(text)
    group.append(button)
  }
  return group
}
