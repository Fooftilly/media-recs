import { afterEach, expect, test, vi } from 'vitest'
import { useRequests, applySnapshot } from './useRequests'
import { request } from './api'

const stops = []
afterEach(() => {
  for (const stop of stops.splice(0)) stop()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  sessionStorage.clear()
})
function snapshot(extra = {}) {
  return {
    settings: { automatic: 1, days: 7, retry_hours: 24 },
    items: [],
    active: null,
    due: 0,
    manual: 0,
    metadata_version: 1,
    overview_version: 1,
    scope: null,
    ...extra,
  }
}
function state() {
  return {
    open: false,
    info: {},
    settings: {},
    group: null,
    ownerKey: 'test',
    error: '',
    notice: '',
  }
}
function setup(ui, api) {
  const requests = useRequests(ui, api, () => '?page=1', vi.fn())
  stops.push(requests.stop)
  return requests
}
test.each([200, 401])('a stale %i response cannot revert a newer save', async (status) => {
  const ui = state()
  const pending = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url, opts) =>
      opts.method === 'PATCH'
        ? Promise.resolve(Response.json(null))
        : new Promise((resolve) => pending.push(resolve)),
    ),
  )
  const api = (...args) => request(ui.ownerKey, ...args)
  const { run } = setup(ui, api)
  const stale = run()
  const update = run(() => api('/items/1', 'PATCH', { rating: 'dislike' }))
  await vi.waitFor(() => expect(pending).toHaveLength(2))
  pending[1](Response.json(snapshot({ items: [{ rating: 'dislike' }] })))
  await update
  pending[0](Response.json(snapshot({ items: [{ rating: 'like' }] }), { status }))
  await stale
  expect(ui.info.items[0].rating).toBe('dislike')
  expect(ui.open).toBe(true)
  expect(sessionStorage.getItem('owner')).toBe('test')
  expect(ui.error).toBe('')
})
test('a rejected action and transient polls retain the action error and recover with bounded backoff', async () => {
  vi.useFakeTimers()
  const ui = state()
  const api = vi.fn().mockResolvedValue(snapshot({ active: 1 }))
  const { run } = setup(ui, api)
  await run()
  expect(vi.getTimerCount()).toBe(1)
  await run(async () => {
    throw Error('Invalid link')
  })
  expect(vi.getTimerCount()).toBe(1)
  api.mockRejectedValue(Error('Offline'))
  for (let n = 0; n < 6; n++) {
    await vi.advanceTimersToNextTimerAsync()
    expect(vi.getTimerCount()).toBe(1)
    expect(ui.error).toBe('Invalid link')
  }
  const count = api.mock.calls.length
  api.mockResolvedValue(snapshot({ manual: 1 }))
  await vi.advanceTimersByTimeAsync(59999)
  expect(api).toHaveBeenCalledTimes(count)
  await vi.advanceTimersByTimeAsync(1)
  expect(api).toHaveBeenCalledTimes(count + 1)
  expect(ui.error).toBe('Invalid link')
  api.mockRejectedValue(Object.assign(Error('Login'), { status: 401 }))
  await vi.advanceTimersByTimeAsync(5000)
  expect(ui.open).toBe(false)
  expect(vi.getTimerCount()).toBe(0)
})
test('polling only fetches a page when metadata changed', async () => {
  vi.useFakeTimers()
  const ui = state()
  const api = vi
    .fn()
    .mockResolvedValueOnce(snapshot({ active: 1 }))
    .mockResolvedValueOnce(snapshot({ active: 1 }))
    .mockResolvedValue(snapshot({ metadata_version: 2 }))
  await setup(ui, api).run()
  await vi.advanceTimersByTimeAsync(10000)
  expect(api.mock.calls.map(([path]) => path)).toEqual([
    '/library?page=1',
    '/queue',
    '/queue',
    '/page?page=1',
  ])
  expect(vi.getTimerCount()).toBe(1)
  await vi.advanceTimersByTimeAsync(59999)
  expect(api).toHaveBeenCalledTimes(4)
  await vi.advanceTimersByTimeAsync(1)
  expect(api.mock.calls[4][0]).toBe('/queue')
})
test('unmount invalidates pending queue reads', async () => {
  vi.useFakeTimers()
  const ui = state()
  const { run, stop } = setup(ui, async () => snapshot({ active: 1 }))
  const loading = run()
  stop()
  await loading
  expect(ui.open).toBe(false)
  expect(vi.getTimerCount()).toBe(0)
})
test('saved mutation retries only the failed read', async () => {
  vi.useFakeTimers()
  const ui = state()
  const api = vi.fn().mockResolvedValue(snapshot())
  const { run } = setup(ui, api)
  await run()
  const write = vi.fn()
  api.mockRejectedValueOnce(Error('offline'))
  await run(write)
  expect(ui.error).toMatch(/Saved/)
  await vi.advanceTimersByTimeAsync(5000)
  expect(write).toHaveBeenCalledTimes(1)
  expect(api).toHaveBeenCalledTimes(3)
})
test('pending settings changes survive cross-tab pause', () => {
  const ui = state()
  applySnapshot(ui, snapshot())
  ui.settings.retry_hours = 8
  applySnapshot(ui, snapshot({ settings: { automatic: 0, days: 7, retry_hours: 24 } }))
  expect(ui.settings).toEqual({ automatic: false, days: 7, retry_hours: 8 })
})

test('a same-scope browse takes over a cancelled overview sync', async () => {
  vi.useFakeTimers()
  const ui = state()
  let query = '?page=1'
  const delayed = Promise.withResolvers()
  const initial = snapshot({ groups: [{ id: 1, name: 'Old' }], rules: [], counts: { all: 1 } })
  const updated = snapshot({
    groups: [{ id: 1, name: 'New' }],
    rules: [{ id: 1 }],
    counts: { all: 2 },
  })
  const api = vi
    .fn()
    .mockResolvedValueOnce(initial)
    .mockReturnValueOnce(delayed.promise)
    .mockImplementation(async (path) => (path.startsWith('/library') ? updated : snapshot()))
  const requests = useRequests(ui, api, () => query, vi.fn())
  await requests.run()
  requests.sync()
  query = '?page=1&query=network'
  requests.cancel()
  await requests.run(null, 'browse')
  delayed.resolve(initial)
  await Promise.resolve()
  expect(api.mock.calls[2][0]).toBe('/library' + query)
  expect(ui.info.groups[0].name).toBe('New')
  expect(ui.info.rules).toEqual([{ id: 1 }])
  expect(ui.info.counts.all).toBe(2)
  expect(vi.getTimerCount()).toBe(1)
  await requests.run(null, 'browse')
  expect(api.mock.calls[3][0]).toBe('/page' + query)
})

test('a rejected action cannot discard a committed write’s idle refresh retry', async () => {
  vi.useFakeTimers()
  const ui = state()
  const api = vi
    .fn()
    .mockResolvedValueOnce(snapshot({ items: [{ rating: 'like' }] }))
    .mockRejectedValueOnce(Error('offline'))
    .mockRejectedValueOnce(Error('still offline'))
    .mockResolvedValue(snapshot({ items: [{ rating: 'dislike' }] }))
  const { run } = setup(ui, api)
  await run()
  const write = vi.fn()
  await run(write)
  const rejected = vi.fn().mockRejectedValue(Error('Invalid group'))
  await run(rejected)
  expect(vi.getTimerCount()).toBe(1)
  await vi.advanceTimersByTimeAsync(5000)
  expect(api).toHaveBeenCalledTimes(3)
  await vi.advanceTimersByTimeAsync(10000)
  expect(ui.info.items[0].rating).toBe('dislike')
  expect(ui.error).toBe('Invalid group')
  expect(api.mock.calls.map(([path]) => path)).toEqual(Array(4).fill('/library?page=1'))
  expect(write).toHaveBeenCalledTimes(1)
  expect(rejected).toHaveBeenCalledTimes(1)
  expect(vi.getTimerCount()).toBe(1)
})

test('browse refreshes the overview after agent inserts before displaying the page', async () => {
  vi.useFakeTimers()
  const ui = state()
  const initial = snapshot({ scope: null, stats: { total: 0 }, counts: { all: 0 } })
  const changedPage = snapshot({
    overview_version: 2,
    total: 30,
    items: Array.from({ length: 25 }, (_, i) => ({ id: i + 1 })),
  })
  const changedOverview = {
    ...changedPage,
    stats: { total: 30 },
    counts: { all: 30 },
    groups: [{ id: 1, name: 'Agent group' }],
    tags: ['Agent tag'],
  }
  const api = vi
    .fn()
    .mockResolvedValueOnce(initial)
    .mockResolvedValueOnce(changedPage)
    .mockResolvedValueOnce(changedOverview)
  const { run } = setup(ui, api)
  await run()
  await run(null, 'browse')
  expect(api.mock.calls.map(([path]) => path)).toEqual([
    '/library?page=1',
    '/page?page=1',
    '/library?page=1',
  ])
  expect(ui.info.total).toBe(30)
  expect(ui.info.stats.total).toBe(30)
  expect(ui.info.items).toHaveLength(25)
  expect(ui.info.groups).toEqual(changedOverview.groups)
  expect(ui.info.tags).toEqual(['Agent tag'])
})

test('idle polling notices scheduled work and returns to idle after completion', async () => {
  vi.useFakeTimers()
  const ui = state()
  const initial = snapshot({ items: [{ metadata_status: 'ready' }] })
  const active = snapshot({ active: 1, due: 1 })
  const finished = snapshot({ metadata_version: 2, items: [{ metadata_status: 'failed' }] })
  const api = vi
    .fn()
    .mockResolvedValueOnce(initial)
    .mockResolvedValueOnce(active)
    .mockResolvedValueOnce(finished)
    .mockResolvedValueOnce(finished)
  await setup(ui, api).run()
  await vi.advanceTimersByTimeAsync(59999)
  expect(api).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(1)
  expect(ui.info.active).toBe(1)
  await vi.advanceTimersByTimeAsync(5000)
  expect(ui.info.items[0].metadata_status).toBe('failed')
  expect(ui.info.active).toBeNull()
  expect(api.mock.calls.map(([path]) => path)).toEqual([
    '/library?page=1',
    '/queue',
    '/queue',
    '/page?page=1',
  ])
  expect(vi.getTimerCount()).toBe(1)
})

test('idle polling detects agent changes while automatic requests are paused', async () => {
  vi.useFakeTimers()
  const ui = state()
  const settings = { automatic: 0, days: 7, retry_hours: 24 }
  const initial = snapshot({ settings, groups: [], tags: [] })
  const version = snapshot({ settings, overview_version: 2 })
  const updated = { ...version, groups: [{ id: 1, name: 'New' }], tags: ['New tag'] }
  const api = vi
    .fn()
    .mockResolvedValueOnce(initial)
    .mockResolvedValueOnce(version)
    .mockResolvedValueOnce(updated)
  await setup(ui, api).run()
  await vi.advanceTimersByTimeAsync(60000)
  expect(api.mock.calls.map(([path]) => path)).toEqual([
    '/library?page=1',
    '/queue',
    '/library?page=1',
  ])
  expect(ui.info.groups).toEqual(updated.groups)
  expect(ui.info.tags).toEqual(updated.tags)
  expect(ui.info.settings.automatic).toBe(false)
})

test('an overview change between a queue check and page read triggers reconciliation', async () => {
  vi.useFakeTimers()
  const ui = state()
  const initial = snapshot({ active: 1, stats: { total: 1 } })
  const changedMetadata = snapshot({ metadata_version: 2 })
  const changedPage = { ...changedMetadata, overview_version: 2, total: 2 }
  const updated = { ...changedPage, stats: { total: 2 } }
  const api = vi
    .fn()
    .mockResolvedValueOnce(initial)
    .mockResolvedValueOnce(changedMetadata)
    .mockResolvedValueOnce(changedPage)
    .mockResolvedValueOnce(updated)
  await setup(ui, api).run()
  await vi.advanceTimersByTimeAsync(5000)
  expect(api.mock.calls.map(([path]) => path)).toEqual([
    '/library?page=1',
    '/queue',
    '/page?page=1',
    '/library?page=1',
  ])
  expect(ui.info.stats.total).toBe(2)
  expect(ui.info.overview_version).toBe(2)
})
