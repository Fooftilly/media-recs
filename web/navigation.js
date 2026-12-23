import { nextTick, watch, onBeforeUnmount } from 'vue'
export function scope(route) {
  const type = route?.params.type
  return type && type !== 'all' ? { media_type: type } : {}
}

const key = 'media-recs-browse'
const privateFields = [
  'tag',
  'tags_all',
  'tags_any',
  'tags_none',
  'channel',
  'creator',
  'transcript_text',
  'language',
]
const sharedFields = [
  'media_type',
  'music_unit',
  'kind',
  'source',
  'status',
  'metadata_status',
  'live_status',
  'captions',
  'date_field',
  'since',
  'until',
  'min_minutes',
  'max_minutes',
  'health',
  'session_id',
  'blocked',
  'favorite',
  'feedback_reason',
  'later',
  'continue_view',
]

// Only a reload in this tab may consume the last pagehide snapshot.
export function resumeBrowse(ui, route) {
  const raw = sessionStorage.getItem(key)
  function discard() {
    sessionStorage.removeItem(key)
    return 0
  }
  if (!raw || !ui.ownerKey || performance.getEntriesByType?.('navigation')[0]?.type !== 'reload')
    return discard()
  let state
  try {
    state = JSON.parse(raw)
  } catch {
    // An interrupted or invalid snapshot must never prevent sign-in.
    return discard()
  }
  if (
    !state?.filters ||
    !['grid', 'list'].includes(state.view) ||
    ![10, 25, 50, 100].includes(state.size) ||
    !Number.isSafeInteger(state.page) ||
    state.page < 1 ||
    ![1, 2, 3].includes(state.span) ||
    typeof state.query !== 'string' ||
    !['all', 'pending', 'like', 'neutral', 'dislike'].includes(state.filter)
  )
    return discard()
  if (state.path !== route.path || state.browsing !== ui.browsing) return discard()
  const {
    filters,
    query,
    group,
    filter,
    sort,
    seed = 0,
    size,
    page,
    span,
    view,
    rememberSearch,
    activeView,
  } = state
  Object.assign(ui, {
    filters,
    query,
    group,
    filter,
    sort,
    seed,
    size,
    page,
    span,
    view,
    rememberSearch,
    activeView,
  })
  // A second reload can interrupt the initial read before pagehide can save.
  // Consume the snapshot only after acceptance or a change of owner.
  watch([() => ui.open && ui.pageReady, () => ui.ownerKey], discard, { once: true, flush: 'sync' })
  return state.top
}

export function bindNavigation(ui, router, top) {
  const route = router.currentRoute
  let focusId
  function save() {
    if (!ui.open || !ui.pageReady) return
    const keep = ui.rememberSearch
    const fields = keep ? [...sharedFields, ...privateFields] : sharedFields
    const filters = Object.fromEntries(
      Object.entries(ui.filters).filter(([k]) => fields.includes(k)),
    )
    const reset = !keep && (ui.query || privateFields.some((k) => ui.filters[k]))
    sessionStorage.setItem(
      key,
      JSON.stringify({
        path: route.value.path,
        filters,
        query: keep ? ui.query : '',
        rememberSearch: keep,
        group: ui.group,
        filter: ui.filter,
        sort: ui.sort,
        seed: ui.seed,
        size: ui.size,
        view: ui.view,
        activeView: reset ? null : ui.activeView,
        browsing: ui.browsing,
        page: reset ? 1 : ui.page,
        span: reset ? 1 : ui.span,
        top: reset ? 0 : ui.detail ? top : window.scrollY,
      }),
    )
  }
  window.addEventListener('pagehide', save)
  watch(
    () => ui.open,
    (open) => {
      if (!open) {
        top = 0
        focusId = null
        sessionStorage.removeItem(key)
      }
    },
  )
  // A page restored from the browser cache can still have its pagehide snapshot.
  watch(
    () => ui.rememberSearch,
    (keep) => {
      if (!keep) sessionStorage.removeItem(key)
    },
    { flush: 'sync' },
  )
  const unbind = router.beforeEach((to, from) => {
    if (from.name !== 'item' && to.name === 'item') {
      top = window.scrollY
      focusId = to.params.id
    }
  })
  ui.goToMedia = (type) => router.push('/media/' + (type || 'all'))
  ui.returnToLibrary = (reset = false, { replace = false } = {}) => {
    if (reset === true) {
      top = 0
      focusId = null
    }
    const path = '/media/' + (ui.filters.media_type || 'all')
    return replace ? router.replace(path) : router.push(path)
  }
  watch(
    route,
    (to, from) => {
      ui.detail = to.name === 'item'
      if (ui.detail || from.name === 'item') ui.clearSelection()
      if (ui.detail) {
        window.scrollTo(0, 0)
        return
      }
      const type = scope(to).media_type
      if (type === ui.filters.media_type) return
      top = 0
      focusId = null
      ui.clearSelection()
      ui.panel = ''
      const filters = { ...ui.filters }
      if (type) filters.media_type = type
      else delete filters.media_type
      ui.filters = filters
      window.scrollTo(0, 0)
    },
    { flush: 'sync' },
  )
  watch(
    () => ui.filters.media_type,
    (type) => {
      if (!ui.detail && type !== scope(route.value).media_type)
        router.replace('/media/' + (type || 'all'))
    },
  )
  watch(
    () => ui.open && ui.pageReady && !ui.detail,
    async (ready) => {
      if (!ready || (!top && !focusId)) return
      await nextTick()
      if (ui.detail || !ui.pageReady) return
      document
        .querySelector('article[data-item="' + focusId + '"] a.title')
        ?.focus({ preventScroll: true })
      window.scrollTo(0, top)
      top = 0
      focusId = null
    },
    { flush: 'post' },
  )
  onBeforeUnmount(() => {
    unbind()
    window.removeEventListener('pagehide', save)
  })
}
