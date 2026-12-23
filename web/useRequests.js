import { forgetKey, keepKey } from './ownerKey'
import { adjacentPage, appendBatch, nextWindow } from './scrollWindow'

const fields = ['automatic', 'days', 'retry_hours']

export function applySnapshot(ui, data) {
  const previous = ui.info.settings
  data.settings.automatic = Boolean(data.settings.automatic)
  for (const key of fields) {
    if (!previous || ui.settings[key] === previous[key]) ui.settings[key] = data.settings[key]
  }
  Object.assign(ui.info, data)
}

// Only reads can supersede reads. A write owns the UI until its refresh ends.
export function useRequests(ui, api, getQuery, broadcast) {
  // Cancellation ends an attempt, not the obligation to refresh the overview.
  let overviewDirty = false
  let syncNeeded = false
  function sync() {
    if (!ui.open) return
    overviewDirty = true
    if (ui.writing) syncNeeded = true
    else run(null, 'sync')
  }
  let generation = 0,
    timer,
    controller,
    failures = 0,
    pollError = ''
  function cancel() {
    generation++
    clearTimeout(timer)
    controller?.abort()
    ui.reading = false
    ui.extending = 0
  }
  function stop() {
    cancel()
    ui.open = false
    overviewDirty = syncNeeded = false
    failures = 0
    pollError = ''
  }
  function expire(error) {
    forgetKey(ui.ownerKey)
    ui.open = false
    ui.ownerKey = ''
    ui.error = error.message
  }
  function needsPage() {
    return ui.loadedQuery !== getQuery()
  }
  function schedule(version) {
    const { active, manual, due, settings } = ui.info
    if (!ui.open) return
    const busy = overviewDirty || needsPage() || active || manual || (due && settings?.automatic)
    const interval = ui.info.index_pending ? 1000 : busy ? 5000 : 60000
    // Idle checks discover scheduled work and changes from MCP or other processes.
    timer = setTimeout(
      () => {
        if (version === generation) return run(null, 'poll')
      },
      Math.min(60000, interval * 2 ** failures),
    )
  }
  async function run(action = null, mode = 'user', edge = null) {
    const direction = edge?.direction ?? 0
    if (ui.writing) return
    if (
      direction &&
      (ui.reading ||
        !ui.pageReady ||
        ui.browsing !== 'scroll' ||
        adjacentPage(ui, direction) < 1 ||
        adjacentPage(ui, direction) > ui.pages)
    )
      return
    cancel()
    const version = generation
    controller = new AbortController()
    const read = (path) => api(path, 'GET', undefined, { signal: controller.signal })
    ui.writing = Boolean(action)
    ui.reading = true
    ui.extending = direction
    if (direction || mode === 'user') ui.edgeError = null
    ui.loadingPage = needsPage()
    if (mode === 'user' || mode === 'browse') ui.error = ui.notice = pollError = ''
    // The main area becomes inert during writes, so the drop event may never arrive.
    if (action && ui.draggedLater) {
      ui.draggedLater = null
      ui.error = 'Queue move cancelled while saving. Drag again after the save finishes.'
    }
    let committed = false
    let query = getQuery()
    // Browsing cannot cancel a write. Its refresh can still be superseded.
    const stale = () => version !== generation || query !== getQuery()
    try {
      if (action) {
        await action()
        // The action itself can change the group, filters or page.
        query = getQuery()
        committed = true
        overviewDirty = true
        broadcast()
      }
      if (version !== generation) return
      let data
      let overview =
        overviewDirty ||
        ui.group !== ui.info.scope ||
        (ui.filters?.media_type || null) !== (ui.info.media_scope || null) ||
        !!ui.filters?.blocked !== !!ui.info.blocked_scope ||
        mode === 'user'
      let page = overview || mode !== 'poll' || needsPage()
      if (!page) {
        data = await read('/queue')
        if (stale()) return
        overview = data.overview_version !== ui.info.overview_version
        page = overview || data.metadata_version !== ui.info.metadata_version
      }
      if (direction && !overview) {
        const batch = await read('/page' + getQuery(adjacentPage(ui, direction), 1))
        // Do not evict cards the reader returned to while this request was in flight.
        if (stale() || !edge.nearby()) return
        data = appendBatch(ui, batch, direction)
        // Re-read the target window in one snapshot if rows may have moved.
        if (!data) overview = true
      }
      if (page && (!direction || overview)) {
        if (overview) overviewDirty = true
        let target = query
        if (direction) {
          const range = nextWindow(ui, direction)
          target = getQuery(range.page, range.span)
        }
        data = await read((overview ? '/library' : '/page') + target)
        if (stale() || (direction && !edge.nearby())) return
        // A page can see a catalog change that occurred even after a queue check.
        // Do not combine newer rows with an older overview.
        if (
          !overview &&
          (data.overview_version !== ui.info.overview_version ||
            (data.metadata_version !== ui.info.metadata_version &&
              ui.info.rules?.some((r) => r.kind === 'channel' && r.preference === 'exclude')))
        ) {
          overviewDirty = true
          overview = true
          data = await read('/library' + query)
          if (stale()) return
        }
        if (
          data.groups &&
          typeof ui.group === 'number' &&
          !data.groups.some((g) => g.id === ui.group) &&
          // A saved view must stay empty until its group is restored.
          !data.views?.some((view) => view.id === ui.activeView)
        ) {
          ui.group = null
          // Changing the group schedules a fresh browse outside a write.
          if (!ui.writing) return
          query = getQuery()
          data = await read('/library' + query)
          if (stale()) return
        }
      }
      if (ui.activeView && data.views) {
        const view = data.views.find((v) => v.id === ui.activeView)
        if (!view) ui.activeView = null
        else if (Object.entries(view.tag_rules).some(([key, value]) => ui.filters[key] !== value)) {
          // The rows in this response still use the old tag rules. The filter
          // watcher schedules a new read, or finally does so during a write.
          ui.filters = { ...ui.filters, ...view.tag_rules }
          ui.activeView = view.id
          return
        }
      }
      applySnapshot(ui, data)
      keepKey(ui.ownerKey)
      ui.open = true
      if (page) {
        // Only a matching response may clamp the requested page.
        ui.page = data.page
        if (ui.browsing === 'scroll')
          ui.span = Math.max(1, Math.ceil(data.items.length / ui.batchSize))
        query = getQuery()
        ui.loadedQuery = query
      }
      if (overview) overviewDirty = false
      failures = 0
      if (ui.error === pollError) ui.error = ''
      pollError = ''
    } catch (error) {
      if (version !== generation) return
      if (error.status === 401) {
        expire(error)
      } else if (direction) {
        ui.edgeError = { direction, message: error.message }
      } else if (mode === 'poll' || mode === 'sync') {
        failures = Math.min(4, failures + 1)
        if (!ui.error || ui.error === pollError) ui.error = pollError = error.message
      } else {
        ui.error = committed ? 'Saved, but refresh failed. ' + error.message : error.message
        if (!committed) ui.notice = ''
      }
    } finally {
      if (version === generation) {
        ui.writing = false
        ui.reading = false
        ui.extending = 0
        ui.loadingPage = false
        if (action && query !== getQuery()) {
          // Even a previously loaded view can predate the write.
          ui.loadedQuery = null
          syncNeeded = true
        }
        if (syncNeeded) {
          syncNeeded = false
          sync()
        } else schedule(version)
      }
    }
  }
  return { run, cancel, stop, sync, expire }
}
