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
