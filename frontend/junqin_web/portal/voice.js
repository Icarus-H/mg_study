export const locales = Object.freeze({
  zh: 'zh-CN', en: 'en-US', de: 'de-DE', fr: 'fr-FR', ja: 'ja-JP',
  ko: 'ko-KR', es: 'es-ES', it: 'it-IT', pt: 'pt-PT', ru: 'ru-RU'
})

// 浏览器独占音频。这里只接收转写文本，不读取音频流，也不触发发送。
export function createVoice({ language = 'zh', signal, onChange }) {
  const Recognition = window.isSecureContext && (window.SpeechRecognition || window.webkitSpeechRecognition)
  const initial = Recognition ? 'idle' : 'unsupported'
  let state = initial
  let active
  let before
  let destroyed = !!signal?.aborted

  function change(next, text) {
    state = next
    onChange(next, text)
  }

  function finish(next, text, action) {
    const current = active
    // 先解除关联，避免迟到的 result/end 把取消或切换后的草稿改回去。
    active = before = undefined
    if (action) current[action]()
    change(next, text)
  }

  function start(draft = '') {
    if (destroyed || active || window.document?.hidden) return
    if (!Recognition) return change('unsupported')
    before = draft
    try {
      const current = active = new Recognition()
      current.lang = locales[language] || locales.zh
      current.interimResults = true
      current.continuous = false
      current.onstart = () => {
        if (active === current && state === 'requesting') change('listening')
      }
      current.onresult = event => {
        if (active !== current) return
        // results 已包含这一轮的最终片段和临时片段，逐次追加会出现重复词。
        const words = Array.from(event.results, result => result[0].transcript).join('')
        if (words.trim()) change('recognizing', before + words)
      }
      current.onerror = event => {
        if (active !== current) return
        if (['not-allowed', 'service-not-allowed'].includes(event.error)) finish('denied')
        else if (event.error === 'no-speech') finish('no_speech')
        else finish('unsupported')
      }
      current.onend = () => {
        if (active === current) finish(state === 'recognizing' ? 'done' : 'no_speech')
      }
      change('requesting')
      current.start()
    } catch (error) {
      finish(['NotAllowedError', 'SecurityError'].includes(error.name) ? 'denied' : 'unsupported')
    }
  }

  function stop() {
    if (active) finish('done', undefined, 'stop')
  }

  function cancel() {
    if (active) finish('idle', before, 'abort')
  }

  function setLanguage(code) {
    if (destroyed) return
    language = code
    if (active) finish(initial, undefined, 'abort')
    else if (state !== initial) change(initial)
  }

  function destroy() {
    destroyed = true
    window.removeEventListener('pagehide', stop)
    window.document?.removeEventListener('visibilitychange', onVisibility)
    signal?.removeEventListener('abort', destroy)
    if (active) finish(initial, undefined, 'abort')
  }

  function onVisibility() {
    if (window.document.hidden) stop()
  }

  if (!destroyed) {
    window.addEventListener('pagehide', stop)
    window.document?.addEventListener('visibilitychange', onVisibility)
    signal?.addEventListener('abort', destroy, { once: true })
  }
  return { start, stop, cancel, setLanguage, destroy, get state() { return state } }
}
