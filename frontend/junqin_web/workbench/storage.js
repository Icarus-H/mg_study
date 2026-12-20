const prefix = 'workbench:'
const key = prefix + 'session'
let controller = new AbortController()

export const sessionToken = () => sessionStorage.getItem(key)
export const sessionSignal = () => controller.signal

export function resetSession(token) {
  controller.abort()
  controller = new AbortController()
  for (const name of Object.keys(sessionStorage)) {
    if (name.startsWith(prefix)) sessionStorage.removeItem(name)
  }
  if (token) sessionStorage.setItem(key, token)
}
