import { useRequests } from './useRequests'
import { computed, reactive, watch, inject, onMounted, onBeforeUnmount } from 'vue'
import { completedLabel, mediaPages } from './media'
import { sessionApi } from './api'

export const libraryKey = Symbol('library')
export const useLibrary = () => inject(libraryKey)

export const ratings = [
  { id: 'like', name: 'Liked', label: 'Like' },
  { id: 'neutral', name: 'Neutral', label: 'Neutral' },
  { id: 'dislike', name: 'Disliked', label: 'Dislike' },
]
export const libraryTabs = [
  { id: 'all', name: 'All media' },
  { id: 'pending', name: 'Unrated' },
  ...ratings,
]
export const options = {
  kind: ['video', 'page', 'work'],
  status: ['pending', { id: 'in_progress', label: 'In progress' }, 'watched', 'dismissed'],
  source: ['owner', 'agent'],
  metadata_status: ['queued', 'ready', 'failed', 'unavailable', 'manual'],
}

export function statusOptions(type) {
  return options.status.map((option) =>
    option === 'watched' ? { id: option, label: completedLabel(type) } : option,
  )
}

export function pageQuery(ui, page = ui.page, span = ui.span) {
  const params = new URLSearchParams({ page, size: ui.batchSize, sort: ui.sort })
  if (span > 1) params.set('span', span)
  if (ui.filter !== 'all') params.set('rating', ui.filter === 'pending' ? 'unrated' : ui.filter)
  for (const [k, v] of Object.entries({
    ...ui.filters,
    group_id: ui.group,
    query: ui.query.trim(),
  }))
    if (v || v === 0) params.set(k, v)
  return '?' + params
}

function routeFilters() {
  const type = /^#\/media\/([a-z_]+)$/.exec(window.location.hash)?.[1]
  return type && type !== 'all' && Object.hasOwn(mediaPages, type) ? { media_type: type } : {}
}
function initialState() {
  return {
    open: false,
    refreshVersion: 0,
    writing: false,
    loadingPage: false,
    loadedQuery: null,
    error: '',
    notice: '',
    recycleUndo: null,
    info: { items: [], groups: [], total: 0 },
    settings: {},
    panel: '',
    view: 'grid',
    checked: [],
    versions: {},
    filters: routeFilters(),
    activeView: null,
    draggedLater: null,
    query: '',
    filter: 'all',
    group: null,
    browsing: localStorage.getItem('yt-recs-browsing') === 'pages' ? 'pages' : 'scroll',
    span: 1,
    extending: 0,
    edgeError: null,
    reading: false,
    page: 1,
    size: 25,
    sort: 'Newest',
  }
}

export function createLibrary() {
  const ui = reactive({
    ...initialState(),
    ownerKey: sessionStorage.getItem('owner') || '',
    pageReady: computed(() => !ui.loadingPage && ui.loadedQuery === pageQuery(ui)),
    topic: computed(() => ui.info.groups.find((g) => g.id === ui.group)),
    topicLabel: computed(() => {
      if (ui.group === 'ungrouped') return 'Ungrouped'
      if (ui.activeView && typeof ui.group === 'number' && !ui.topic) return 'Deleted group'
      return ui.topic?.name
    }),
    batchSize: computed(() => (ui.browsing === 'scroll' ? 24 : ui.size)),
    pages: computed(() => Math.max(1, Math.ceil(ui.info.total / ui.batchSize))),
    show: null,
  })
  let channel, debounce, noticeTimer
  watch(
    () => [ui.notice, ui.writing],
    ([text, writing]) => {
      clearTimeout(noticeTimer)
      if (text && !writing)
        noticeTimer = setTimeout(() => {
          ui.notice = ''
        }, 5000)
    },
    { flush: 'sync' },
  )
  const { run, stop, cancel, sync, expire } = useRequests(
    ui,
    (...args) => ui.api(...args),
    (page, span) => pageQuery(ui, page, span),
    () => channel?.postMessage('changed'),
  )
  watch(
    () => ui.ownerKey,
    (key, previous, onCleanup) => {
      if (previous !== undefined) {
        stop()
        clearTimeout(debounce)
        sessionStorage.removeItem('owner')
        Object.assign(ui, initialState())
      }
      const session = new AbortController()
      onCleanup(() => session.abort())
      ui.api = sessionApi(key, session.signal, expire)
    },
    { immediate: true, flush: 'sync' },
  )
  function refresh() {
    // Explicit refresh also invalidates open panels with time-dependent data.
    ui.refreshVersion++
    return run()
  }
  const change = (path, method, body) =>
    run(async () => {
      await ui.api(path, method, body)
      ui.notice = 'Changes saved'
    })
  function lock() {
    ui.ownerKey = ''
    location.reload()
  }
  function toggle(item, on) {
    if (on) {
      if (!ui.pageReady) return
      ui.versions[item.id] = item.edit_version
    } else delete ui.versions[item.id]
    ui.checked = Object.keys(ui.versions).map(Number)
  }
  function clearSelection() {
    ui.checked = []
    ui.versions = {}
  }
  function recycleItems(ids, versions) {
    const selected = [...ids]
    return run(async () => {
      const result = await ui.api('/bulk', 'POST', {
        ids: selected,
        versions: { ...versions },
        action: 'delete',
      })
      for (const id of selected) delete ui.versions[id]
      ui.checked = Object.keys(ui.versions).map(Number)
      ui.recycleUndo = { id: result.undo_id, count: selected.length }
    })
  }
  function changeRecycle(id, method) {
    return run(async () => {
      await ui.api('/recycle/' + id, method)
      if (ui.recycleUndo?.id === id) ui.recycleUndo = null
      ui.notice = method === 'POST' ? 'Change restored' : 'Changes saved'
    })
  }
  Object.assign(ui, {
    run,
    refresh,
    change,
    lock,
    toggle,
    clearSelection,
    recycleItems,
    changeRecycle,
  })
  watch(
    [() => ui.filters, () => ui.group],
    () => {
      ui.activeView = null
    },
    { deep: true, flush: 'sync' },
  )
  function reload() {
    if (!ui.open || ui.writing) return
    cancel()
    ui.loadingPage = true
    clearTimeout(debounce)
    debounce = setTimeout(() => {
      if (ui.open && !ui.writing) run(null, 'browse')
    }, 180)
  }
  watch(
    () => [ui.filters, ui.query, ui.filter, ui.group, ui.size, ui.sort, ui.browsing],
    () => {
      ui.page = ui.span = 1
      ui.edgeError = null
      reload()
    },
    { deep: true, flush: 'sync' },
  )
  watch(
    () => ui.browsing,
    (value) => localStorage.setItem('yt-recs-browsing', value),
  )
  // Accepting a server-clamped page must not schedule another browse.
  ui.goToPage = (page) => {
    if (!ui.pageReady || page === ui.page) return
    ui.page = page
    ui.span = 1
    ui.edgeError = null
    reload()
  }
  function openPage() {
    const type = routeFilters().media_type
    if ((ui.filters.media_type || '') === (type || '')) return
    const filters = { ...ui.filters }
    if (type) filters.media_type = type
    else delete filters.media_type
    clearSelection()
    ui.filters = filters
    ui.panel = ''
    window.scrollTo(0, 0)
  }
  ui.goToMedia = (type) => {
    const hash = '#/media/' + (type || 'all')
    if (window.location.hash === hash) openPage()
    else window.location.hash = hash
  }
  watch(
    () => ui.filters.media_type,
    (type) => {
      if ((type || '') !== (routeFilters().media_type || ''))
        window.history.replaceState(null, '', '#/media/' + (type || 'all'))
    },
    { flush: 'sync' },
  )
  onMounted(() => {
    window.addEventListener('hashchange', openPage)
    channel = new BroadcastChannel('media-recs')
    channel.onmessage = sync
    if (ui.ownerKey) refresh()
  })
  onBeforeUnmount(() => {
    window.removeEventListener('hashchange', openPage)
    stop()
    clearTimeout(debounce)
    clearTimeout(noticeTimer)
    channel?.close()
  })
  return ui
}

// Built-in shortcuts stay on the current page. Routes and saved views set their own scope.
export function applyPageFilters(ui, filters) {
  applyView(ui, { media_type: ui.filters.media_type, ...filters })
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
