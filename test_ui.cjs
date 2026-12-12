const test = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')

for (const staleStatus of [200, 401]) {
  test('late library response cannot revert rating or login (' + staleStatus + ')', async () => {
    let component
    const pending = []
    const storage = new Map()
    vm.runInNewContext(fs.readFileSync('web/app.js', 'utf8'), {
      Vue: { createApp(c) { component = c; return { mount() {} } } },
      sessionStorage: {
        getItem: key => storage.get(key),
        setItem: (key, value) => storage.set(key, value),
        removeItem: key => storage.delete(key),
      },
      fetch: (url, options) => options.method === 'PATCH'
        ? Promise.resolve(Response.json(null))
        : new Promise(resolve => pending.push(resolve)),
      clearTimeout,
    })
    const ui = { ...component.data(), ...component.methods, key: 'test' }
    const old = ui.refresh()
    const update = ui.run(() => ui.api('/items/1', 'PATCH', { rating: 'dislike' }))
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(pending.length, 2)
    const result = rating => ({ groups: [], items: [{ id: 1, rating }] })
    pending[1](Response.json(result('dislike')))
    await update
    pending[0](Response.json(result('like'), { status: staleStatus }))
    await old
    assert.equal(ui.items[0].rating, 'dislike')
    assert.equal(ui.open, true)
    assert.equal(storage.get('owner'), 'test')
    assert.equal(ui.error, '')
  })
}

function fixture(env = {}) {
  let component
  vm.runInNewContext(fs.readFileSync('web/app.js', 'utf8'), {
    Vue: { createApp(c) { component = c; return { mount() {} } } },
    sessionStorage: { getItem() {}, setItem() {}, removeItem() {} }, clearTimeout, ...env,
  })
  const ui = { ...component.data(), ...component.methods, beforeUnmount: component.beforeUnmount, directives: component.directives }
  for (const [name, getter] of Object.entries(component.computed))
    Object.defineProperty(ui, name, { get: getter.bind(ui) })
  return ui
}

test('a pending save owns its dialog until completion', async () => {
  const ui = fixture()
  let resolve, closed = 0
  ui.api = () => new Promise(done => { resolve = done })
  ui.load = async () => {}
  ui.$refs = {dialog: {close() { closed++ }}}
  ui.mode = 'comment'
  ui.selected = {id:1}
  ui.comment = 'Practical examples'
  const saving = ui.submit()
  ui.show('topic')
  assert.equal(ui.mode, 'comment')
  assert.equal(ui.comment, 'Practical examples')
  assert.equal(closed, 0)
  resolve()
  await saving
  assert.equal(closed, 1)
  assert.equal(ui.saving, false)
})

test('combine status, tag, search, sorting and page selection', () => {
  const ui = fixture()
  ui.items = Array.from({length:21}, (_,id)=>({
    id, status: id%2 ? 'dismissed':'watched', title: 'Demo', metadata: {},
    groups: [], tags: ['Lab'], user_comment:'Routing', created:'2026-01-' + String(21-id).padStart(2, '0') + ' 00:00:00',
  }))
  ui.filters = {status:'watched',tag:'lab',since:'2025-12-01'}
  ui.query = 'routing'
  ui.sort = 'Oldest'
  ui.size = 10
  assert.equal(ui.pages,2)
  ui.togglePage(true)
  ui.page = 2
  assert.equal(ui.pageItems[0].id,0)
  ui.togglePage(true)
  assert.equal(ui.checked.length,11)
  ui.togglePage(false)
  assert.equal(ui.checked.length,10)
})

test('refresh picks up another tab’s pause without dropping a pending retry edit', async () => {
  const ui = fixture()
  const settings = { automatic: 1, days: 7, retry_hours: 24 }
  const writes = []
  ui.api = async (path, method, body) => {
    if (path === '/library') return { settings: { ...settings }, items: [], groups: [] }
    writes.push([path, method, JSON.stringify(body)])
    Object.assign(settings, body)
  }
  await ui.refresh()
  ui.settings.retry_hours = 8
  settings.automatic = 0
  await ui.refresh()
  assert.equal(ui.settings.automatic, false)
  assert.equal(ui.settings.retry_hours, 8)
  await ui.saveSettings()
  assert.deepEqual(writes, [['/settings', 'PATCH', '{"retry_hours":8}']])
  assert.equal(settings.automatic, 0)
})

test('added date sort uses creation time and ID to break ties after imports', () => {
  const ui = fixture()
  ui.items = [3, 2, 1].map(id => ({
    id, title: 'Saved', metadata: {}, tags: [],
    created: id === 3 ? '2025-12-31 23:59:59' : '2026-01-01 00:00:00',
  }))
  assert.deepEqual(ui.shown.map(i => i.id), [2, 1, 3])
  ui.sort = 'Oldest'
  assert.deepEqual(ui.shown.map(i => i.id), [3, 1, 2])
})

test('active queue recovers after rejected writes and transient polls', async () => {
  const timers = new Map()
  const ui = fixture({
    setTimeout(fn, delay) { timers.set(fn, delay); return fn },
    clearTimeout(fn) { timers.delete(fn) },
  })
  ui.api = async () => ({ active: 1, items: [], groups: [] })
  await ui.refresh()
  assert.equal(timers.size, 1)
  await ui.run(async () => { throw Error('Invalid link') })
  assert.equal(timers.size, 1)
  const poll = async () => {
    const [fn] = timers.keys()
    timers.delete(fn)
    await fn()
  }
  ui.api = async () => { throw Error('Offline') }
  for (let i = 0; i < 6; i++) {
    await poll()
    assert.equal(timers.size, 1)
    assert.equal(ui.error, 'Invalid link')
  }
  assert.equal(timers.get(ui.timer), 60000)
  ui.api = async () => ({ manual: 1, items: [], groups: [] })
  await poll()
  assert.equal(timers.get(ui.timer), 5000)
  assert.equal(ui.error, 'Invalid link')
  ui.api = async () => { throw Object.assign(Error('Login'), {status:401}) }
  await poll()
  assert.equal(ui.open, false)
  assert.equal(timers.size, 0)
})

test('unmount invalidates an in-flight queue refresh', async () => {
  let resolve
  const ui = fixture({setTimeout: () => assert.fail('scheduled after unmount')})
  ui.api = () => new Promise(done => { resolve = done })
  const loading = ui.refresh()
  ui.beforeUnmount()
  resolve({active: 1, items: [], groups: []})
  await loading
  assert.equal(ui.open, false)
})

test('idle second tab lazy-loads only through the owner thumbnail endpoint', async () => {
  const settings = { automatic: true, days: 7, retry_hours: 24 }
  const requests = []
  let visible
  const first = fixture()
  const second = fixture({
    AbortController,
    IntersectionObserver: class {
      constructor(callback) { visible = callback }
      observe() {}
      disconnect() {}
    },
    fetch: async (url, opts) => {
      requests.push([url, opts.headers.Authorization])
      return new Response(null, {status: settings.automatic ? 200 : 204})
    },
  })
  first.api = second.api = async (path, method, body) => {
    if (path === '/library') return { settings: {...settings}, items: [], groups: [] }
    Object.assign(settings, body)
  }
  await Promise.all([first.refresh(), second.refresh()])
  const image = {}
  const directive = second.directives.thumbnail
  directive.mounted(image, {value: {id: 7, owner: 'owner'}})
  first.settings.automatic = false
  await first.saveSettings()
  assert.equal(second.info.settings.automatic, true)
  assert.equal(second.timer, null)
  await visible([{isIntersecting: true}])
  assert.deepEqual(requests, [['/items/7/thumbnail', 'Bearer owner']])
  assert.equal(image.hidden, true)
  assert.equal(image.src, undefined)
  directive.unmounted(image)
  const template = fs.readFileSync('web/index.html', 'utf8')
  assert.match(template, /v-thumbnail=/)
  assert.doesNotMatch(template, /i\.ytimg\.com/)
})
