import { ref, watch } from 'vue'
import { useLibrary } from './useLibrary'

export function useReport(url) {
  const ui = useLibrary(),
    data = ref(null),
    error = ref('')
  watch(
    () => [url(), ui.info.overview_version, ui.info.metadata_version, ui.refreshVersion],
    ([path], _, cleanup) => {
      const controller = new AbortController()
      const signal = controller.signal
      data.value = null
      error.value = ''
      const timer = setTimeout(async () => {
        try {
          const result = await ui.api(path, 'GET', undefined, { signal, standalone: true })
          if (!signal.aborted) data.value = result
        } catch (e) {
          if (!signal.aborted) error.value = e.message
        }
      }, 120)
      cleanup(() => {
        clearTimeout(timer)
        controller.abort()
      })
    },
    { immediate: true },
  )
  return { data, error }
}

export function applyView(ui, spec) {
  const { query = '', rating = 'all', group_id = null, sort = 'Newest', ...filters } = spec
  Object.assign(ui, {
    query,
    filter: rating === 'unrated' ? 'pending' : rating,
    group: group_id,
    sort,
    filters,
    panel: '',
    page: 1,
    span: 1,
  })
  window.scrollTo(0, 0)
}
