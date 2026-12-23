import { useRequests } from './useRequests'
import { computed, reactive, watch, inject, onMounted, onBeforeUnmount } from 'vue'
import { completedLabel } from './media'
import { bindNavigation, resumeBrowse, scope } from './navigation'
import { request, sessionApi } from './api'
import {
  forgetAllKeys,
  forgetKey,
  holdsKey,
  isRemembered,
  rememberedKey,
  rememberKey,
  savedKey,
  saveLockWarning,
  takeLockWarning,
} from './ownerKey'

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

// Keep the choice when navigating away, but don't apply it to other media or saved views.
export function activeFilters(filters) {
  if (!filters.music_unit || !filters.media_type || filters.media_type === 'music') return filters
  return { ...filters, music_unit: undefined }
}

export function pageQuery(ui, page = ui.page, span = ui.span) {
  const params = new URLSearchParams({ page, size: ui.batchSize, sort: ui.sort })
  if (ui.sort === 'Random') params.set('seed', ui.seed)
  if (span > 1) params.set('span', span)
  if (ui.filter !== 'all') params.set('rating', ui.filter === 'pending' ? 'unrated' : ui.filter)
  for (const [k, v] of Object.entries({
    ...activeFilters(ui.filters),
    group_id: ui.group,
    query: ui.query.trim(),
  }))
    if (v || v === 0) params.set(k, v)
  return '?' + params
}

function initialState(route) {
  return {
    open: false,
    refreshVersion: 0,
    writing: false,
    loadingPage: false,
    loadedQuery: null,
    error: '',
    notice: '',
    hidden: null,
    recycleUndo: null,
    changeUndo: null,
    info: { items: [], groups: [], total: 0 },
    settings: {},
    panel: '',
    view: 'grid',
    checked: [],
    versions: {},
    filters: scope(route),
    detail: route?.name === 'item',
    detailTitle: '',
    rememberSearch: false,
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
    seed: 0,
  }
}

export function createLibrary(router) {
  const ui = reactive({
    ...initialState(router?.currentRoute.value),
    ownerKey: savedKey(),
    locking: false,
    remembering: false,
    error: takeLockWarning(),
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
  if (router) bindNavigation(ui, router, resumeBrowse(ui, router.currentRoute.value))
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
        forgetKey(previous)
        Object.assign(ui, initialState(router?.currentRoute.value))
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
  // Locking ends the session in every tab and revokes the key this browser remembers,
  // even if this tab signed in with another one.
  async function lock() {
    const keys = forgetAllKeys(ui.ownerKey)
    ui.locking = true
    ui.ownerKey = ''
    channel?.postMessage('locked')
    const signal = AbortSignal.timeout(5000)
    const results = await Promise.allSettled(
      keys.map((key) => request(key, '/browsers/current', 'DELETE', undefined, { signal })),
    )
    // An unknown key was already revoked.
    if (results.some(({ reason }) => reason && reason.status !== 401))
      saveLockWarning(
        'Library locked and the key removed from this browser. The app did not confirm that it was revoked. After you sign in, revoke this browser in Library tools.',
      )
    location.reload()
  }
  // A browser has one key, which its tabs share. Two tabs can sign in at the same time.
  const rememberBrowser = (key) =>
    navigator.locks.request('media-recs-remember', async () => {
      const held = rememberedKey()
      if (held) {
        await request(key, '/queue')
        try {
          await request(held, '/queue')
          return held
        } catch (error) {
          // Replace a key that was revoked or expired.
          if (error.status !== 401) throw error
        }
      }
      const { token } = await request(key, '/browsers', 'POST')
      rememberKey(token)
      // Firefox shows the stored key to other tabs only after this task ends.
      // Keep the lock until then, or the next tab finds no key and adds another.
      await new Promise((resolve) => setTimeout(resolve))
      return token
    })
  async function signIn(remember) {
    if (ui.remembering) return
    if (remember && !isRemembered(ui.ownerKey)) {
      ui.error = ''
      ui.remembering = true
      try {
        ui.ownerKey = await rememberBrowser(ui.ownerKey)
      } catch (error) {
        ui.error = error.message
        return
      } finally {
        ui.remembering = false
      }
    }
    return refresh()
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
  function recycleItems(ids, versions, done) {
    const selected = [...ids]
    return run(async () => {
      const result = await ui.api('/bulk', 'POST', {
        ids: selected,
        versions: { ...versions },
        action: 'delete',
      })
      for (const id of selected) delete ui.versions[id]
      ui.checked = Object.keys(ui.versions).map(Number)
      ui.hidden = null
      ui.recycleUndo = { id: result.undo_id, count: selected.length }
      await done?.()
    })
  }
  function changeRecycle(id, method) {
    return run(async () => {
      await ui.api('/recycle/' + id, method)
      if (ui.recycleUndo?.id === id) ui.recycleUndo = null
      if (ui.changeUndo?.id === id) ui.changeUndo = null
      ui.notice = method === 'POST' ? 'Change restored' : 'Changes saved'
    })
  }
  // Tell the owner when the current view leaves out what they just added.
  async function reportHidden(ids) {
    ui.hidden = null
    if (!ids.length) return
    try {
      const hidden = await ui.api('/items/hidden' + pageQuery(ui), 'POST', ids)
      if (hidden.length) ui.hidden = { id: hidden[0], count: hidden.length }
    } catch {
      // The items are saved. Only this hint is missing.
    }
  }
  Object.assign(ui, {
    run,
    reportHidden,
    refresh,
    change,
    lock,
    signIn,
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
    () => [ui.filters, ui.query, ui.filter, ui.group, ui.size, ui.sort, ui.seed, ui.browsing],
    () => {
      // The notice described the view that the owner just left.
      ui.hidden = null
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
  onMounted(() => {
    channel = new BroadcastChannel('media-recs')
    channel.onmessage = ({ data }) => {
      if (data !== 'locked') return sync()
      // A tab that is loading, or failed to load, already holds a key.
      if (!ui.open && !holdsKey(ui.ownerKey)) return
      ui.ownerKey = ''
      location.reload()
    }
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

// Built-in shortcuts stay on the current page. Routes and saved views set their own scope.
export function applyPageFilters(ui, filters) {
  applyView(ui, { media_type: ui.filters.media_type, ...filters })
}

export function applyView(ui, spec) {
  const {
    query = '',
    rating = 'all',
    group_id = null,
    sort = 'Newest',
    seed = 0,
    ...filters
  } = spec
  Object.assign(ui, {
    query,
    filter: rating === 'unrated' ? 'pending' : rating,
    group: group_id,
    sort,
    seed,
    filters,
    panel: '',
    page: 1,
    span: 1,
  })
  if (ui.detail) ui.returnToLibrary(true)
  window.scrollTo(0, 0)
}
