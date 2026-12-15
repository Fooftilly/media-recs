import { ref, watch } from 'vue'
import { useLibrary } from './useLibrary'

export function useReport(url, { retainOnRefresh = false } = {}) {
  const ui = useLibrary(),
    data = ref(null),
    loading = ref(false),
    error = ref('')
  watch(
    () => [url(), ui.info.overview_version, ui.info.metadata_version, ui.refreshVersion],
    ([path], previous, cleanup) => {
      const controller = new AbortController()
      const signal = controller.signal
      loading.value = true
      if (!retainOnRefresh || path !== previous?.[0]) data.value = null
      error.value = ''
      const timer = setTimeout(async () => {
        try {
          const result = await ui.api(path, 'GET', undefined, { signal, standalone: true })
          if (!signal.aborted) data.value = result
        } catch (e) {
          if (!signal.aborted) {
            data.value = null
            error.value = e.message
          }
        } finally {
          if (!signal.aborted) loading.value = false
        }
      }, 120)
      cleanup(() => {
        clearTimeout(timer)
        controller.abort()
      })
    },
    { immediate: true },
  )
  return { data, error, loading }
}
