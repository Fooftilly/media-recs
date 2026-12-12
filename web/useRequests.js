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
  }
  function stop() {
    cancel()
    ui.open = false
    overviewDirty = syncNeeded = false
    failures = 0
    pollError = ''
  }
  function expire(error) {
    sessionStorage.removeItem('owner')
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
    // Idle checks discover scheduled work and changes from MCP or other processes.
    timer = setTimeout(
      () => {
        if (version === generation) return run(null, 'poll')
      },
      busy ? Math.min(60000, 5000 * 2 ** failures) : 60000,
    )
  }
  async function run(action = null, mode = 'user') {
    if (ui.writing) return
    cancel()
    const version = generation
    controller = new AbortController()
    const read = (path) => api(path, 'GET', undefined, { signal: controller.signal })
    ui.writing = Boolean(action)
    ui.loadingPage = needsPage()
    if (mode === 'user' || mode === 'browse') ui.error = ui.notice = pollError = ''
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
      let overview = overviewDirty || ui.group !== ui.info.scope || mode === 'user'
      let page = overview || mode !== 'poll' || needsPage()
      if (!page) {
        data = await read('/queue')
        if (stale()) return
        overview = data.overview_version !== ui.info.overview_version
        page = overview || data.metadata_version !== ui.info.metadata_version
      }
      if (page) {
        if (overview) overviewDirty = true
        data = await read((overview ? '/library' : '/page') + query)
        if (stale()) return
        // A page can see a catalog change that occurred even after a queue check.
        // Do not combine newer rows with an older overview.
        if (!overview && data.overview_version !== ui.info.overview_version) {
          overviewDirty = true
          overview = true
          data = await read('/library' + query)
          if (stale()) return
        }
        if (data.groups && ui.group && !data.groups.some((g) => g.id === ui.group)) {
          ui.group = null
          // Changing the group schedules a fresh browse outside a write.
          if (!ui.writing) return
          query = getQuery()
          data = await read('/library' + query)
          if (stale()) return
        }
      }
      applySnapshot(ui, data)
      sessionStorage.setItem('owner', ui.ownerKey)
      ui.open = true
      if (page) {
        // Only a matching response may clamp the requested page.
        if (ui.page !== data.page) {
          ui.page = data.page
          query = getQuery()
        }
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
