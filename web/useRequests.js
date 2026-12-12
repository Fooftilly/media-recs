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
  let syncNeeded = false
  function sync() {
    if (!ui.open) return
    if (ui.writing) syncNeeded = true
    else run(null, 'sync')
  }
  let generation = 0,
    timer,
    controller,
    failures = 0,
    pollError = '',
    pending = false
  function cancel() {
    generation++
    clearTimeout(timer)
    controller?.abort()
  }
  function stop() {
    cancel()
    ui.open = false
  }
  function schedule(version) {
    const { active, manual, due, settings } = ui.info
    if (!ui.open || !(pending || active || manual || (due && settings?.automatic))) return
    timer = setTimeout(
      () => {
        if (version === generation) return run(null, 'poll')
      },
      Math.min(60000, 5000 * 2 ** failures),
    )
  }
  async function run(action = null, mode = 'user') {
    if (ui.writing) return
    cancel()
    const version = generation
    controller = new AbortController()
    const read = (path) => api(path, 'GET', undefined, { signal: controller.signal })
    ui.writing = Boolean(action)
    if (mode === 'user' || mode === 'browse') ui.error = ui.notice = pollError = ''
    let committed = false
    try {
      if (action) {
        await action()
        committed = true
        broadcast()
      }
      if (version !== generation) return
      let data
      const query = getQuery()
      if (mode === 'poll' && !pending) {
        data = await read('/queue')
        if (version !== generation) return
        if (data.metadata_version !== ui.info.metadata_version) data = await read('/page' + query)
      } else {
        data = await read(
          (mode === 'browse' && ui.group === ui.info.scope && !pending ? '/page' : '/library') +
            query,
        )
      }
      if (version !== generation) return
      if (data.groups && ui.group && !data.groups.some((g) => g.id === ui.group)) {
        ui.group = null
        if (!ui.writing) return
        data = await read('/library' + getQuery())
        if (version !== generation) return
      }
      applySnapshot(ui, data)
      sessionStorage.setItem('owner', ui.ownerKey)
      ui.open = true
      pending = false
      failures = 0
      if (ui.error === pollError) ui.error = ''
      pollError = ''
    } catch (error) {
      if (version !== generation) return
      if (error.status === 401) {
        sessionStorage.removeItem('owner')
        ui.open = false
        ui.ownerKey = ''
        ui.error = error.message
      } else if (mode === 'poll' || mode === 'sync') {
        failures = Math.min(4, failures + 1)
        if (mode === 'sync') pending = true
        if (!ui.error || ui.error === pollError) ui.error = pollError = error.message
      } else {
        pending = committed || mode === 'browse'
        ui.error = committed ? 'Saved, but refresh failed. ' + error.message : error.message
        if (!committed) ui.notice = ''
      }
    } finally {
      if (version === generation) {
        ui.writing = false
        if (syncNeeded) {
          syncNeeded = false
          sync()
        } else schedule(version)
      }
    }
  }
  return { run, cancel, stop, sync }
}
