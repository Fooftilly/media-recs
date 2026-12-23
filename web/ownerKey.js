// The startup key stays in one tab. Only a key made for this browser outlives it.
const stored = 'media-recs-owner'
const failed = 'media-recs-lock'

export const isRemembered = (key) => key.startsWith('media-owner.')
export const savedKey = () => localStorage.getItem(stored) || sessionStorage.getItem('owner') || ''
export function keepKey(key) {
  if (!isRemembered(key)) sessionStorage.setItem('owner', key)
}
export function rememberKey(key) {
  localStorage.setItem(stored, key)
}
export function forgetKey(key) {
  sessionStorage.removeItem('owner')
  // Another tab may have signed in again with a newer key.
  if (localStorage.getItem(stored) === key) localStorage.removeItem(stored)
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
