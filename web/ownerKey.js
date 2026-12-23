// The startup key stays in one tab. Only a key made for this browser outlives it.
const stored = 'media-recs-owner'
const failed = 'media-recs-lock'

export const isRemembered = (key) => key.startsWith('media-owner.')
export const rememberedKey = () => localStorage.getItem(stored)
export const savedKey = () => rememberedKey() || sessionStorage.getItem('owner') || ''
// A key that someone is still typing is not held yet.
export const holdsKey = (key) =>
  isRemembered(key) || (key && sessionStorage.getItem('owner') === key)
export function keepKey(key) {
  if (!isRemembered(key)) sessionStorage.setItem('owner', key)
}
export function rememberKey(key) {
  localStorage.setItem(stored, key)
}
export function forgetKey(key) {
  sessionStorage.removeItem('owner')
  // Another tab may have signed in again with a newer key.
  if (rememberedKey() === key) localStorage.removeItem(stored)
}
// The tab that locks may use another key than the browser remembers. Return both to revoke.
export function forgetAllKeys(key) {
  const keys = new Set([key, rememberedKey() || ''].filter(isRemembered))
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
