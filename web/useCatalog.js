import { ref, watch, onBeforeUnmount } from 'vue'
import { useLibrary } from './useLibrary'

export function useCatalog(inputs, title, creator, year) {
  const ui = useLibrary()
  const results = ref(null),
    loading = ref(false),
    error = ref(''),
    page = ref(1)
  const picker = ref(null)
  const filled = new Map()
  let request
  function reset() {
    request?.abort()
    loading.value = false
    results.value = null
    error.value = ''
  }
  watch(inputs, reset, { flush: 'sync' })
  onBeforeUnmount(reset)
  async function lookup(path, body) {
    reset()
    request = new AbortController()
    const { signal } = request
    loading.value = true
    try {
      const result = await ui.api(path, 'POST', body, { standalone: true, signal })
      if (!signal.aborted) {
        results.value = result
        page.value = body.page || 1
      }
    } catch (e) {
      if (!signal.aborted) error.value = e.message
    } finally {
      if (!signal.aborted) loading.value = false
    }
  }
  function suggest(record) {
    // Switching editions may replace our suggestions, never an owner's edits.
    for (const [field, value] of [
      [title, record.title.slice(0, 250).replace(/[\uD800-\uDBFF]$/, '')],
      [creator, record.authors?.[0] || ''],
      [year, record.year || ''],
    ]) {
      if (!String(field.value || '').trim() || field.value === filled.get(field)) {
        field.value = value
        filled.set(field, value)
      }
    }
  }
  return { results, loading, error, page, picker, lookup, reset, suggest }
}
