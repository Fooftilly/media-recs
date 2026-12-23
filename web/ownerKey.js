// The startup key stays in one tab. Only a key made for this browser outlives it.
const stored = 'media-recs-owner'
const failed = 'media-recs-lock'

export const isRemembered = (key) => key.startsWith('media-owner.')
// Tabs that signed in separately each add a key. Keep them all, newest first, so locking
// can revoke every one.
const rememberedKeys = () => (localStorage.getItem(stored) || '').split(' ').filter(Boolean)
export const savedKey = () => rememberedKeys()[0] || sessionStorage.getItem('owner') || ''
// A key that someone is still typing is not held yet.
export const holdsKey = (key) =>
  isRemembered(key) || (key && sessionStorage.getItem('owner') === key)
export function keepKey(key) {
  if (!isRemembered(key)) sessionStorage.setItem('owner', key)
}
export function rememberKey(key) {
  localStorage.setItem(stored, [key, ...rememberedKeys()].join(' '))
}
export function forgetKey(key) {
  sessionStorage.removeItem('owner')
  // Another tab may use a different key.
  const rest = rememberedKeys().filter((other) => other !== key)
  if (rest.length) localStorage.setItem(stored, rest.join(' '))
  else localStorage.removeItem(stored)
}
// Returns the keys that still have to be revoked.
export function forgetAllKeys(key) {
  const keys = new Set([key, ...rememberedKeys()].filter(isRemembered))
  sessionStorage.removeItem('owner')
  localStorage.removeItem(stored)
  return [...keys]
}

// Locking reloads the page to clear its memory. Carry one message across.
export function saveLockWarning(text) {
  sessionStorage.setItem(failed, text)
}
export function takeLockWarning() {
  const text = sessionStorage.getItem(failed) || ''
  sessionStorage.removeItem(failed)
  return text
}
