import { useRequests } from './useRequests'
import { computed, reactive, watch, inject, onMounted, onBeforeUnmount } from 'vue'
import { sessionApi } from './api'

export const libraryKey = Symbol('library')
export const useLibrary = () => inject(libraryKey)

export const ratings = [
  { id: 'like', name: 'Liked', label: 'Like' },
  { id: 'neutral', name: 'Neutral', label: 'Neutral' },
  { id: 'dislike', name: 'Disliked', label: 'Dislike' },
]
export const libraryTabs = [
  { id: 'all', name: 'All links' },
  { id: 'pending', name: 'Unrated' },
  ...ratings,
]
export const options = {
  kind: ['video', 'page'],
  status: ['pending', 'watched', 'dismissed'],
  source: ['owner', 'agent'],
  metadata_status: ['queued', 'ready', 'failed', 'unavailable'],
}

export function pageQuery(ui) {
  const params = new URLSearchParams({ page: ui.page, size: ui.size, sort: ui.sort })
  if (ui.filter !== 'all') params.set('rating', ui.filter === 'pending' ? 'unrated' : ui.filter)
  for (const [k, v] of Object.entries({
    ...ui.filters,
    group_id: ui.group,
    query: ui.query.trim(),
  }))
    if (v) params.set(k, v)
  return '?' + params
}

function initialState() {
  return {
    open: false,
    writing: false,
    loadingPage: false,
    loadedQuery: null,
    error: '',
    notice: '',
    info: { items: [], groups: [], total: 0 },
    settings: {},
    panel: '',
    view: 'grid',
    checked: [],
    versions: {},
    filters: {},
    query: '',
    filter: 'all',
    group: null,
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
    pages: computed(() => Math.max(1, Math.ceil(ui.info.total / ui.size))),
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
    () => pageQuery(ui),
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
  const refresh = () => run()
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
  Object.assign(ui, { run, refresh, change, lock, toggle, clearSelection })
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
    () => [ui.filters, ui.query, ui.filter, ui.group, ui.size, ui.sort],
    () => {
      ui.page = 1
      reload()
    },
    { deep: true, flush: 'sync' },
  )
  // Accepting a server-clamped page must not schedule another browse.
  ui.goToPage = (page) => {
    if (!ui.pageReady || page === ui.page) return
    ui.page = page
    reload()
  }
  onMounted(() => {
    channel = new BroadcastChannel('yt-recs')
    channel.onmessage = sync
    if (ui.ownerKey) refresh()
  })
  onBeforeUnmount(() => {
    stop()
    clearTimeout(debounce)
    clearTimeout(noticeTimer)
    channel?.close()
  })
  return ui
}
