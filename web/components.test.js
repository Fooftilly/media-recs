import { createMemoryHistory } from 'vue-router'
import { libraryRouter } from './router'
import LibraryTools from './components/LibraryTools.vue'
import LibraryStats from './components/LibraryStats.vue'
import { expect, test, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive, nextTick, provide, h } from 'vue'
import EditorDialog from './components/EditorDialog.vue'
import MetadataQueue from './components/MetadataQueue.vue'
import ItemMetadata from './components/ItemMetadata.vue'
import MediaCover from './components/MediaCover.vue'
import RatingControls from './components/RatingControls.vue'
import BulkControls from './components/BulkControls.vue'
import { applyView, createLibrary, libraryKey, pageQuery } from './useLibrary'
import { thumbnail } from './thumbnail'
import { request } from './api'

function render(component, ui, props = {}) {
  return mount(component, { props, global: { provide: { [libraryKey]: ui } } })
}
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  sessionStorage.clear()
  localStorage.clear()
})
test('a pending save owns the dialog until completion', async () => {
  let finish
  const ui = reactive({
    info: { groups: [] },
    run: (fn) => fn(),
    api: () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  })
  const wrapper = render(EditorDialog, ui)
  const dialog = wrapper.get('dialog').element
  dialog.showModal = vi.fn()
  dialog.close = vi.fn()
  wrapper.vm.show('comment', { id: 1, metadata: {} })
  await nextTick()
  await wrapper.get('textarea').setValue('Practical examples')
  await wrapper.get('form').trigger('submit')
  wrapper.vm.show('topic')
  expect(wrapper.get('textarea').element.value).toBe('Practical examples')
  expect(wrapper.get('fieldset').element.disabled).toBe(true)
  expect(dialog.close).not.toHaveBeenCalled()
  finish()
  await flushPromises()
  expect(dialog.close).toHaveBeenCalledOnce()
  expect(wrapper.get('fieldset').element.disabled).toBe(false)
})
test('rolling reports wait for slow reads and discard them on a period change or close', async () => {
  vi.useFakeTimers()
  const pending = Promise.withResolvers()
  const report = { totals: { picks: 1, like_pct: 100 }, rows: [] }
  const api = vi.fn().mockResolvedValue(report)
  const panel = mount(LibraryStats, {
    global: {
      provide: { [libraryKey]: reactive({ info: {}, api }) },
      stubs: { OwnerStats: true },
    },
  })
  const period = (name) =>
    panel.findAll('[aria-label="Period"] button').find((button) => button.text() === name)
  try {
    await period('30 days').trigger('click')
    await flushPromises()
    api.mockReturnValueOnce(pending.promise)
    await vi.advanceTimersByTimeAsync(180000)
    expect(api).toHaveBeenCalledTimes(3)
    const signal = api.mock.calls[2][3].signal
    expect(signal.aborted).toBe(false)
    await period('90 days').trigger('click')
    expect(signal.aborted).toBe(true)
    pending.resolve({ totals: { picks: 0 }, rows: [] })
    await flushPromises()
    expect(panel.get('.metric').text()).toContain('100%')
    expect(vi.getTimerCount()).toBe(1)
    panel.unmount()
    expect(vi.getTimerCount()).toBe(0)
  } finally {
    if (panel.exists()) panel.unmount()
    vi.useRealTimers()
  }
})
test('metadata form sends only changed settings', async () => {
  const settings = { days: 7, retry_hours: 24, automatic: false }
  const ui = reactive({
    settings: { ...settings, retry_hours: 8 },
    info: { settings, stats: { total: 0 }, queue: {} },
    api: vi.fn(),
    run: (fn) => fn(),
  })
  await render(MetadataQueue, ui).get('form').trigger('submit')
  expect(ui.api).toHaveBeenCalledWith('/settings', 'PATCH', { retry_hours: 8 })
})
test('clicking an active rating clears it with the displayed version', async () => {
  const ui = reactive({ run: (fn) => fn(), api: vi.fn() })
  const w = render(RatingControls, ui, { item: { id: 4, rating: 'like', edit_version: 9 } })
  await w.get('.like').trigger('click')
  expect(ui.api).toHaveBeenCalledWith('/items/4', 'PATCH', { rating: null, edit_version: 9 })
})
test('the rating strip leaves shortcuts with a modifier to the browser', async () => {
  const ui = { run: vi.fn(), api: vi.fn() }
  const item = { id: 4, rating: null, status: 'pending', edit_version: 1, media_type: 'book' }
  const w = render(RatingControls, ui, { item })
  const strip = w.get('[role=toolbar]').element
  const press = (key, init = {}) => {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init })
    strip.querySelector('button').dispatchEvent(event)
    return event.defaultPrevented
  }
  expect(press('ArrowRight')).toBe(true)
  for (const modifier of ['altKey', 'ctrlKey', 'metaKey', 'shiftKey'])
    for (const key of ['ArrowLeft', 'ArrowRight', 'Home', 'End'])
      expect(press(key, { [modifier]: true })).toBe(false)
})
test('idle tab lazy-loads through the authenticated owner endpoint after a pause', async () => {
  sessionStorage.setItem('owner', 'owner')
  let visible
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        visible = cb
      }
      observe() {}
      disconnect() {}
    },
  )
  const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetch)
  const el = document.createElement('img')
  thumbnail.mounted(el, { value: { id: 7, api: request.bind(null, 'owner') } })
  expect(fetch).not.toHaveBeenCalled()
  await visible([{ isIntersecting: true }])
  expect(fetch).toHaveBeenCalledWith(
    '/items/7/thumbnail',
    expect.objectContaining({
      headers: expect.objectContaining({ Authorization: 'Bearer owner' }),
    }),
  )
  expect(el.hidden).toBe(true)
  expect(el.src).toBe('')
  thumbnail.unmounted(el)
})

test('old rows cannot be selected during debounce, a delayed read, or a failed replacement', async () => {
  vi.useFakeTimers()
  vi.stubGlobal(
    'BroadcastChannel',
    class {
      close() {}
    },
  )
  const snapshot = {
    scope: null,
    stats: { total: 2 },
    total: 1,
    counts: { all: 2 },
    groups: [],
    items: [{ id: 10, edit_version: 0 }],
    settings: { automatic: false },
    page: 1,
  }
  const pending = Promise.withResolvers()
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce(Response.json(snapshot))
      .mockReturnValueOnce(pending.promise)
      .mockResolvedValueOnce(Response.json({ ...snapshot, items: [{ id: 20, edit_version: 0 }] })),
  )
  let ui
  const wrapper = mount({
    setup() {
      ui = createLibrary()
      provide(libraryKey, ui)
      return () => (ui.open ? h(BulkControls) : null)
    },
  })
  try {
    await ui.refresh()
    await nextTick()
    const select = () => wrapper.get('input[type=checkbox]')
    ui.query = 'new'
    await nextTick()
    expect(select().element.disabled).toBe(true)
    await vi.advanceTimersByTimeAsync(180)
    await select().trigger('change')
    expect(ui.checked).toEqual([])
    expect(select().element.disabled).toBe(true)
    pending.reject(Error('offline'))
    await vi.advanceTimersByTimeAsync(0)
    expect(ui.error).toBe('offline')
    expect(select().element.disabled).toBe(true)
    await ui.refresh()
    await select().setValue(true)
    expect(ui.checked).toEqual([20])
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})

test('each editor mode labels the dialog with its active heading', async () => {
  const ui = reactive({ info: { groups: [] }, error: '' })
  const wrapper = render(EditorDialog, ui)
  const dialog = wrapper.get('dialog')
  dialog.element.showModal = vi.fn()
  for (const [mode, label] of Object.entries({
    edit: 'Edit details',
    transcript: 'Saved transcript',
    links: 'Add media',
    comment: 'Your comment',
    tags: 'Add tags',
    rename: 'Rename group',
    topic: 'New group',
  })) {
    wrapper.vm.show(mode, { title: 'Title', metadata: {}, name: 'Topic' })
    await nextTick()
    const id = dialog.attributes('aria-labelledby')
    expect(id).toBeTruthy()
    expect(wrapper.get('h2').attributes('id')).toBe(id)
    expect(wrapper.get('h2').text()).toBe(label)
  }
})

test('a successful export retry clears the earlier failure', async () => {
  const ui = reactive({
    info: { tags: [], companions: [] },
    topic: null,
    error: '',
    api: vi
      .fn()
      .mockRejectedValueOnce(Error('Export failed'))
      .mockResolvedValueOnce(new Blob(['{}'])),
  })
  const wrapper = render(LibraryTools, ui)
  const download = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:test', revokeObjectURL: vi.fn() })
  const button = wrapper.get('button')
  await button.trigger('click')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toBe('Export failed')
  await button.trigger('click')
  await flushPromises()
  expect(download).toHaveBeenCalledOnce()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})

test('a transient thumbnail failure retries on re-entry and releases the image', async () => {
  let notify
  const disconnect = vi.fn()
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        notify = cb
      }
      observe() {}
      disconnect = disconnect
    },
  )
  const revokeObjectURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: () => 'blob:preview', revokeObjectURL })
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(new Response('image'))
  vi.stubGlobal('fetch', fetch)
  const el = document.createElement('img')
  thumbnail.mounted(el, { value: { id: 2, api: request.bind(null, 'owner') } })
  await notify([{ isIntersecting: true }])
  expect(el.hidden).toBe(false)
  expect(disconnect).not.toHaveBeenCalled()
  await notify([{ isIntersecting: false }])
  expect(fetch).toHaveBeenCalledTimes(1)
  await notify([{ isIntersecting: true }])
  expect(el.src).toBe('blob:preview')
  expect(el.style.visibility).not.toBe('hidden')
  expect(disconnect).toHaveBeenCalled()
  thumbnail.unmounted(el)
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:preview')
})

test.each(['refresh', 'save'])('%s accepts page clamping', async (operation) => {
  vi.useFakeTimers()
  vi.stubGlobal(
    'BroadcastChannel',
    class {
      close() {}
      postMessage() {}
    },
  )
  const data = {
    scope: null,
    stats: { total: 51 },
    total: 51,
    groups: [],
    items: [],
    settings: { automatic: false },
    page: 3,
  }
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json(data))
    .mockResolvedValueOnce(Response.json({ ...data, total: 50, page: 2 }))
    .mockResolvedValueOnce(Response.json({ ...data, total: 50, page: 2 }))
  vi.stubGlobal('fetch', fetch)
  let ui
  const wrapper = mount({
    setup() {
      ui = createLibrary()
      ui.browsing = 'pages'
      ui.page = 3
      return () => null
    },
  })
  try {
    await ui.refresh()
    expect(ui.page).toBe(3)
    if (operation === 'save') await ui.run(vi.fn())
    else await ui.refresh()
    expect(ui.page).toBe(2)
    expect(ui.loadedQuery).toContain('page=2&')
    expect(ui.pageReady).toBe(true)
    await vi.advanceTimersByTimeAsync(500)
    expect(fetch).toHaveBeenCalledTimes(2)
    await ui.refresh()
    expect(fetch.mock.calls[2][0]).toContain('page=2&')
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})

test('expired downloads clear all owner state and late results stay in their original session', async () => {
  vi.stubGlobal(
    'BroadcastChannel',
    class {
      close() {}
    },
  )
  const snapshot = {
    items: [{ id: 1, edit_version: 0, title: 'Original' }],
    settings: { automatic: false, days: 7 },
    groups: [],
    scope: null,
    page: 1,
  }
  const late = Promise.withResolvers()
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json(snapshot))
    .mockReturnValueOnce(late.promise)
    .mockResolvedValueOnce(Response.json({ detail: 'Expired' }, { status: 401 }))
    .mockResolvedValueOnce(
      Response.json({ ...snapshot, items: [{ id: 1, edit_version: 0, title: 'New' }] }),
    )
  vi.stubGlobal('fetch', fetch)
  let ui
  const wrapper = mount({
    setup() {
      ui = createLibrary()
      return () => null
    },
  })
  try {
    ui.ownerKey = 'first'
    await ui.refresh()
    ui.toggle(ui.info.items[0], true)
    expect(ui.checked).toEqual([1])
    ui.query = 'private'
    ui.settings.days = 42
    ui.filters.tag = 'old'
    const oldApi = ui.api
    const download = oldApi('/export/json', 'GET', undefined, { binary: true })
    await expect(
      oldApi('/items/1/thumbnail', 'GET', undefined, { binary: true }),
    ).rejects.toMatchObject({ status: 401 })
    expect(ui.open).toBe(false)
    expect(ui.checked).toEqual([])
    expect(ui.versions).toEqual({})
    expect(ui.settings).toEqual({})
    expect(ui.filters).toEqual({})
    expect(ui.query).toBe('')
    expect(ui.info.items).toEqual([])
    expect(ui.loadedQuery).toBeNull()
    expect(sessionStorage.getItem('owner')).toBeNull()
    ui.ownerKey = 'next'
    await ui.refresh()
    late.resolve(Response.json({ detail: 'Old error' }, { status: 401 }))
    await expect(download).rejects.toMatchObject({ status: 401 })
    await expect(oldApi('/import', 'POST', {})).rejects.toMatchObject({ name: 'AbortError' })
    expect(fetch).toHaveBeenCalledTimes(4)
    expect(ui.open).toBe(true)
    expect(ui.info.items[0].title).toBe('New')
    expect(sessionStorage.getItem('owner')).toBe('next')
  } finally {
    wrapper.unmount()
  }
})

test('a sort change during a save refresh cannot expose the old page or overwrite the new page number', async () => {
  vi.stubGlobal(
    'BroadcastChannel',
    class {
      close() {}
      postMessage() {}
    },
  )
  const snapshot = {
    scope: null,
    stats: { total: 51 },
    total: 51,
    groups: [],
    items: [{ id: 10, edit_version: 0 }],
    settings: { automatic: false },
    page: 3,
  }
  const oldPage = Promise.withResolvers()
  const currentPage = Promise.withResolvers()
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json(snapshot))
    .mockResolvedValueOnce(Response.json({}))
    .mockReturnValueOnce(oldPage.promise)
    .mockReturnValueOnce(currentPage.promise)
  vi.stubGlobal('fetch', fetch)
  let ui
  const wrapper = mount({
    setup() {
      ui = createLibrary()
      ui.browsing = 'pages'
      ui.page = 3
      provide(libraryKey, ui)
      return () => (ui.open ? h(BulkControls) : null)
    },
  })
  try {
    await ui.refresh()
    const save = ui.change('/items/10', 'PATCH', { rating: 'like' })
    await flushPromises()
    expect(fetch.mock.calls[2][0]).toBe('/library?page=3&size=25&sort=Newest')
    expect(ui.writing).toBe(true)
    await wrapper.get('.sort select').setValue('Title')
    expect(ui.pageReady).toBe(false)
    oldPage.resolve(Response.json({ ...snapshot, page: 2, items: [{ id: 20, edit_version: 0 }] }))
    await save
    await nextTick()
    expect(ui.pageReady).toBe(false)
    expect(ui.page).toBe(1)
    expect(wrapper.get('input[type=checkbox]').element.disabled).toBe(true)
    expect(fetch.mock.calls[3][0]).toBe('/library?page=1&size=25&sort=Title')
    currentPage.resolve(
      Response.json({ ...snapshot, page: 1, items: [{ id: 30, edit_version: 0 }] }),
    )
    await flushPromises()
    expect(ui.pageReady).toBe(true)
    await wrapper.get('input[type=checkbox]').setValue(true)
    expect(ui.checked).toEqual([30])
    expect(ui.notice).toBe('Changes saved')
    expect(fetch).toHaveBeenCalledTimes(4)
  } finally {
    wrapper.unmount()
  }
})

test('bulk status and group buttons require a valid choice and clear it when the operation changes', async () => {
  const ui = reactive({
    info: { groups: [{ id: 7, name: 'Engineering' }], total: 1, items: [{ id: 1 }] },
    filters: { media_type: 'video' },
    checked: [1],
    versions: { 1: 3 },
    sort: 'Newest',
    pageReady: true,
    run: (fn) => fn(),
    api: vi.fn(),
    clearSelection: vi.fn(),
  })
  const w = render(BulkControls, ui)
  const choose = async (label, text) =>
    w
      .findAll('[aria-label="' + label + '"] button')
      .find((b) => b.text() === text)
      .trigger('click')
  const disabled = () => w.get('form > button').element.disabled
  await choose('Bulk action', 'Status')
  expect(disabled()).toBe(true)
  await choose('Bulk status', 'Watched')
  expect(disabled()).toBe(false)
  await choose('Bulk action', 'Group')
  expect(disabled()).toBe(true)
  await choose('Bulk group', 'Engineering')
  expect(disabled()).toBe(false)
  expect(ui.api).not.toHaveBeenCalled()
  await w.get('form').trigger('submit')
  expect(ui.api).toHaveBeenCalledWith(
    '/bulk',
    'POST',
    expect.objectContaining({ action: 'group', group_id: 7, versions: { 1: 3 } }),
  )
  ui.info.groups = []
  await nextTick()
  expect(disabled()).toBe(true)
})

test('refreshes fill untouched fields and never promote publisher metadata to owner overrides', async () => {
  const item = {
    id: 4,
    youtube_id: 'abcdefghijk',
    edit_version: 3,
    media_type: 'video',
    creator: '',
    release_year: null,
    title: '',
    metadata: {
      title: 'On steel',
      channel: 'Local',
      description: 'First',
      duration_seconds: 0,
      view_count: 999,
    },
    corrections: { channel: 'Local' },
    defaults: { channel: 'Publisher' },
  }
  const ui = reactive({ info: { items: [item] }, api: vi.fn(), run: (fn) => fn() })
  const wrapper = render(EditorDialog, ui)
  const dialog = wrapper.get('dialog').element
  dialog.showModal = vi.fn()
  dialog.close = vi.fn()
  wrapper.vm.show('edit', item)
  await nextTick()
  const field = (name) => wrapper.get('#meta-' + name)
  expect(field('title').element.value).toBe('On steel')
  expect(field('duration_seconds').element.value).toBe('0')
  expect(field('channel').element.value).toBe('Local')
  await wrapper.get('[aria-label="Reset Channel to source"]').trigger('click')
  expect(field('channel').element.value).toBe('Publisher')
  await field('description').setValue('My draft')
  await field('duration_seconds').setValue('27')
  ui.info.items = [
    { ...item, metadata: { ...item.metadata, title: 'New title', description: 'Updated' } },
  ]
  await nextTick()
  expect(field('title').element.value).toBe('New title')
  expect(field('description').element.value).toBe('My draft')
  ui.info.items = [{ ...item, edit_version: 4 }]
  await wrapper.get('form').trigger('submit')
  expect(ui.api).toHaveBeenCalledWith('/items/4/details', 'PUT', {
    edit_version: 3,
    media_type: 'video',
    creator: '',
    release_year: null,
    title: '',
    corrections: { description: 'My draft', duration_seconds: 27 },
  })
})

test('a partial page selection keeps original edit versions and requires an explicit bulk rating', async () => {
  const ui = reactive({
    info: {
      total: 2,
      items: [
        { id: 1, edit_version: 8 },
        { id: 2, edit_version: 1 },
      ],
    },
    filters: {},
    checked: [1, 9],
    versions: { 1: 4, 9: 7 },
    sort: 'Newest',
    pageReady: true,
    toggle: vi.fn(),
    run: vi.fn(),
    clearSelection: vi.fn(),
  })
  const wrapper = render(BulkControls, ui)
  const select = wrapper.get('input[type=checkbox]')
  expect(select.element.indeterminate).toBe(true)
  expect(wrapper.text()).toContain('1 off page')
  await select.setValue(true)
  expect(ui.toggle).toHaveBeenCalledTimes(1)
  expect(ui.toggle).toHaveBeenCalledWith(ui.info.items[1], true)
  expect(wrapper.get('form > button').element.disabled).toBe(true)
  await wrapper.get('form').trigger('submit')
  expect(ui.run).not.toHaveBeenCalled()
  await wrapper.get('[aria-label="Bulk rating"] button').trigger('click')
  expect(wrapper.get('form > button').element.disabled).toBe(false)
  wrapper.unmount()
})

test('a failed manual page lookup offers an owner retry even with automation enabled', async () => {
  const ui = reactive({ info: { settings: { automatic: true } } })
  const item = {
    id: 1,
    url: 'https://example.org',
    source: 'agent',
    metadata: {},
    metadata_status: 'failed',
    automatic_metadata: 0,
  }
  const card = render(ItemMetadata, ui, { item })
  expect(card.text()).toContain('Retry failed lookups')
  expect(card.text()).not.toContain('A retry is scheduled')
  await card.setProps({ item: { ...item, source: 'owner', automatic_metadata: 1 } })
  expect(card.text()).toContain('A retry is scheduled')
  expect(card.text()).not.toContain('Retry failed lookups')
})

test('media navigation preserves filters but resets the result window and selection', async () => {
  const router = libraryRouter(createMemoryHistory())
  await router.push('/media/video')
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  vi.stubGlobal(
    'BroadcastChannel',
    class {
      close() {}
    },
  )
  let ui
  const wrapper = mount({
    setup() {
      ui = createLibrary(router)
      return () => null
    },
  })
  const navigate = (type) => router.push('/media/' + type)
  try {
    applyView(ui, {
      media_type: 'video',
      rating: 'like',
      group_id: 7,
      status: 'in_progress',
      tag: 'network',
      query: 'routing',
      sort: 'Title',
      live_status: 'not_live',
      captions: 'saved',
      transcript_text: 'router',
    })
    ui.activeView = 3
    ui.page = 4
    ui.span = 2
    ui.checked = [1]
    ui.versions = { 1: 4 }
    ui.loadedQuery = pageQuery(ui)
    const before = new URLSearchParams(pageQuery(ui))
    // Re-selecting the current scope is intentionally a no-op.
    await ui.goToMedia('video')
    expect(ui.page).toBe(4)
    expect(ui.checked).toEqual([1])
    expect(ui.activeView).toBe(3)
    await ui.goToMedia('book')
    expect(ui.filters.media_type).toBe('book')
    expect(ui.page).toBe(1)
    expect(ui.span).toBe(1)
    expect(ui.checked).toEqual([])
    expect(ui.versions).toEqual({})
    expect(ui.activeView).toBeNull()
    expect(ui.pageReady).toBe(false)
    before.delete('span')
    before.set('page', '1')
    for (const type of ['book', 'reading', 'all', 'video']) {
      await navigate(type)
      if (type === 'all') before.delete('media_type')
      else before.set('media_type', type)
      expect(Object.fromEntries(new URLSearchParams(pageQuery(ui)))).toEqual(
        Object.fromEntries(before),
      )
    }
    ui.rememberSearch = true
    sessionStorage.setItem('media-recs-browse', JSON.stringify({ query: ui.query }))
    ui.rememberSearch = false
    expect(sessionStorage.getItem('media-recs-browse')).toBeNull()
    ui.group = 'ungrouped'
    await navigate('film')
    expect(ui.group).toBe('ungrouped')
    applyView(ui, { media_type: 'music', rating: 'unrated' })
    expect(ui.filter).toBe('pending')
    expect(ui.group).toBeNull()
    expect(ui.query).toBe('')
    expect(ui.filters).toEqual({ media_type: 'music' })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/media/music')
    ui.filters.music_unit = 'album'
    await navigate('film')
    expect(ui.filters.media_type).toBe('film')
    expect(new URLSearchParams(pageQuery(ui)).has('music_unit')).toBe(false)
    await navigate('music')
    expect(new URLSearchParams(pageQuery(ui)).get('music_unit')).toBe('album')
    await flushPromises()
    for (const spec of [{ media_type: 'book' }, {}]) {
      await router.push('/item/7')
      applyView(ui, spec)
      ui.activeView = 9
      expect(ui.filters).toEqual(spec)
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/media/' + (spec.media_type || 'all'))
      expect(ui.filters).toEqual(spec)
      expect(ui.activeView).toBe(9)
    }
  } finally {
    wrapper.unmount()
  }
})

test('book sorting and bulk completion keep the shared API values', async () => {
  const ui = reactive({
    info: { groups: [], total: 1, items: [{ id: 1 }] },
    filters: { media_type: 'book' },
    checked: [1],
    versions: { 1: 3 },
    sort: 'Newest',
    pageReady: true,
    run: (fn) => fn(),
    api: vi.fn(),
    clearSelection: vi.fn(),
  })
  const wrapper = render(BulkControls, ui)
  const choose = (group, label) =>
    wrapper
      .findAll('[aria-label="' + group + '"] button')
      .find((button) => button.text() === label)
      .trigger('click')
  expect(wrapper.get('.sort select').get('[value=Channel]').text()).toBe('Author')
  await wrapper.get('.sort select').setValue('Channel')
  expect(ui.sort).toBe('Channel')
  await choose('Bulk action', 'Status')
  await choose('Bulk status', 'Read')
  await wrapper.get('form').trigger('submit')
  expect(ui.api).toHaveBeenCalledWith(
    '/bulk',
    'POST',
    expect.objectContaining({ action: 'status', value: 'watched' }),
  )
  wrapper.unmount()
})

test('the metadata queue names a paused source and when it resumes', () => {
  const until = Date.UTC(2030, 0, 2, 12) / 1000
  const info = { queue: {}, stats: { total: 2 }, due: 1, paused: { 'youtube.com': until } }
  const panel = render(MetadataQueue, reactive({ info, settings: {}, change: vi.fn() }))
  expect(panel.text()).toContain('youtube.com is limiting requests')
  expect(panel.text()).toContain(new Date(until * 1000).toLocaleString())
  info.paused = {}
  expect(
    render(MetadataQueue, reactive({ info, settings: {}, change: vi.fn() })).text(),
  ).not.toContain('limiting')
})

test('Continue loads covers only while automatic requests are on', () => {
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      observe() {}
      disconnect() {}
    },
  )
  for (const automatic of [true, false]) {
    const ui = reactive({
      checked: [],
      filters: { continue_view: 'next' },
      info: { settings: { automatic } },
      api: vi.fn(),
    })
    const item = { id: 1, media_type: 'video', youtube_id: 'abcdefghijk', title: 'A', metadata: {} }
    const cover = render(MediaCover, ui, { item })
    expect(cover.find('img').exists()).toBe(automatic)
  }
})
