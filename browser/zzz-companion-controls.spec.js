import { test, expect } from '@playwright/test'

const original = 'yt-recs.18793.' + 'a'.repeat(43)
const replacement = 'yt-recs.18793.' + 'b'.repeat(43)
const first = 'ytPanel0001'
const second = 'ytPanel0002'

async function fixture(page, request, route, storage = {}, respond = () => ({ ok: true })) {
  const script = await (await request.get('/assets/yt-recs.user.js')).text()
  await page.route('**/*', (r) =>
    r.fulfill({
      contentType: 'text/html',
      body: `<ytd-video-renderer><a id="video-title" href="/watch?v=${first}">Results</a></ytd-video-renderer>
 <ytd-watch-flexy video-id="${first}"><ytd-watch-metadata><h1>Panel demo</h1></ytd-watch-metadata><video></video></ytd-watch-flexy>`,
    }),
  )
  await page.goto('https://www.youtube.com/' + route)
  await page.exposeFunction('reply', respond)
  await page.evaluate(
    (values) => {
      const attach = Element.prototype.attachShadow
      Element.prototype.attachShadow = function (options) {
        const root = attach.call(this, options)
        if (this.id === 'yt-recs-companion') window.panelRoot = root
        return root
      }
      window.store = values
      window.commands = {}
      window.sent = []
      window.GM_getValue = (k, f) => window.store[k] ?? f
      window.GM_setValue = (k, v) => (window.store[k] = v)
      window.GM_registerMenuCommand = (n, fn) => (window.commands[n] = fn)
      window.confirm = () => true
      window.alert = (t) => (window.notice = t)
      window.GM_xmlhttpRequest = async ({ headers, data, url, onload, onerror }) => {
        const body = JSON.parse(data)
        window.sent.push({ ...body, key: headers.Authorization })
        const result = await window.reply({ headers, body, url })
        if (!result) return onerror()
        onload({ status: result.status || 200, responseText: JSON.stringify(result) })
      }
      Object.defineProperty(document.querySelector('video'), 'duration', { value: 1200 })
    },
    { browserKey: original, ...storage },
  )
  await page.addScriptTag({ content: script })
}
const menu = (page, name) =>
  page.evaluate((name) => window.commands['media-recs · ' + name](), name)
const sent = (page) => page.evaluate(() => window.sent.map((r) => r.action || 'save'))
const pause = (page, time) =>
  page.locator('video').evaluate((node, t) => {
    node.currentTime = t
    node.dispatchEvent(new Event('pause'))
  }, time)
const navigate = (page, id) =>
  page.evaluate((id) => {
    history.pushState({}, '', '/watch?v=' + id)
    window.dispatchEvent(new Event('yt-navigate-finish'))
  }, id)
async function click(page, label) {
  const point = () =>
    page.evaluate((label) => {
      const node = [...window.panelRoot.querySelectorAll('button')].find(
        (b) => b.textContent === label,
      )
      if (!node || node.disabled || !node.offsetWidth) return null
      node.scrollIntoView({ block: 'nearest' })
      const r = node.getBoundingClientRect()
      return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
    }, label)
  await expect.poll(point).toBeTruthy()
  const { x, y } = await point()
  await page.mouse.click(x, y)
}

test('card save follows a replaced anchor', async ({ page, request }) => {
  await fixture(page, request, 'results?search_query=linux', {}, () => ({ inserted: true }))
  await page.locator('#video-title').evaluate((node) => node.replaceWith(node.cloneNode(true)))
  await page.locator('.yt-recs-card').click()
  await expect.poll(() => sent(page)).toEqual(['save'])
})
test('401 on a channel card reconnects on retry', async ({ page, request }) => {
  await fixture(page, request, '@lab/videos', {}, ({ headers }) =>
    headers.Authorization === 'Bearer ' + original ? { status: 401 } : { inserted: true },
  )
  const card = page.locator('.yt-recs-card')
  await card.click()
  await expect(card).toContainText('Reconnect')
  page.once('dialog', (d) => d.accept(replacement))
  await card.click()
  await expect(card).toHaveText('✓ Saved to media-recs')
  expect(await page.evaluate(() => window.store.browserKey)).toBe(replacement)
})
test('a new library must resolve its own position before automatic updates', async ({
  page,
  request,
}) => {
  await fixture(page, request, 'watch?v=' + first, { progress: true }, ({ headers, body }) =>
    body.action === 'resume'
      ? { seconds: headers.Authorization === 'Bearer ' + original ? 0 : 900 }
      : { ok: true },
  )
  await pause(page, 15)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress'])
  await page.evaluate((key) => (window.store.browserKey = key), replacement)
  await pause(page, 25)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress', 'resume'])
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('button').textContent))
    .toContain('Choose Resume')
})
test('restart waits for a pending automatic update before setting zero', async ({
  page,
  request,
}) => {
  let release
  const held = new Promise((resolve) => (release = resolve))
  await fixture(page, request, 'watch?v=' + first, { progress: true }, async ({ body }) => {
    if (body.action === 'resume') return { seconds: 0 }
    if (body.seconds === 930) await held
    return { ok: true }
  })
  await pause(page, 930)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress'])
  await page.evaluate(() => {
    window.restart = window.commands['media-recs · Restart playback']()
  })
  const before = await sent(page)
  release()
  await page.evaluate(() => window.restart)
  expect(before).toEqual(['resume', 'progress'])
  expect(
    await page.evaluate(() =>
      window.sent.filter((x) => x.action === 'progress').map((x) => x.seconds),
    ),
  ).toEqual([930, 0])
  expect(await page.locator('video').evaluate((node) => node.currentTime)).toBe(0)
})
test('drag, hide rated videos, edit tags and rate from the panel', async ({
  page,
  request,
  baseURL,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const issued = await request.post('/companion/keys', {
    headers,
    data: { name: 'Panel test', scopes: ['rate', 'status', 'tag', 'tag_suggestions'] },
  })
  const key = (await issued.json()).token
  const write = async (url, data) =>
    expect((await request.post(url, { headers, data })).ok()).toBeTruthy()
  await write('/items', {
    urls: ['https://youtu.be/' + second],
    rating: 'neutral',
    tags: ['Panel tag'],
  })
  await fixture(
    page,
    request,
    'watch?v=' + first,
    { browserKey: key },
    async ({ url, body, headers }) => {
      expect(url.startsWith(baseURL + '/companion/')).toBeTruthy()
      const response = await request.post(url, { headers, data: body })
      return response.ok() ? await response.json() : { status: response.status() }
    },
  )
  const host = page.locator('#yt-recs-companion')
  const start = await host.boundingBox()
  await page.mouse.move(start.x + 25, start.y + 20)
  await page.mouse.down()
  await page.mouse.move(80, 100, { steps: 6 })
  await page.mouse.up()
  expect(await sent(page)).toEqual([])
  const moved = await host.boundingBox()
  expect(moved.x).toBeCloseTo(55, 0)
  await click(page, 'Rate ▴')
  await click(page, 'Hide rated videos')
  await expect.poll(() => sent(page)).toEqual(['status'])
  await expect(host).toBeVisible()
  await navigate(page, second)
  await expect.poll(() => sent(page)).toEqual(['status', 'status'])
  await expect(host).toBeHidden()
  await navigate(page, first)
  await expect(host).toBeVisible()
  expect((await host.boundingBox()).x).toBeCloseTo(moved.x, 0)
  await click(page, 'Save to media-recs')
  await click(page, 'Rate ▴')
  await page.evaluate(() => window.panelRoot.querySelector('input').focus())
  await page.keyboard.type('pan')
  await expect.poll(() => sent(page)).toContain('tag_suggestions')
  await click(page, 'Panel tag')
  await click(page, 'Add tags')
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('[role=status]').textContent))
    .toBe('Tags added')
  await click(page, 'Neutral')
  await expect(host).toBeHidden()
  await navigate(page, first)
  await expect(host).toBeHidden()
  const items = (await (await request.get('/page?query=' + first, { headers })).json()).items
  expect(items[0]).toMatchObject({ rating: 'neutral', tags: ['Panel tag'] })
  await menu(page, 'Show video controls')
  await click(page, 'Like')
  await expect(host).toBeHidden()
  await menu(page, 'Show video controls')
  await click(page, 'Dislike')
  await expect(host).toBeHidden()
  expect(
    (await (await request.get('/page?query=' + first, { headers })).json()).items[0].rating,
  ).toBe('dislike')
})

test('failed rating stays visible and a delayed success cannot hide a different video', async ({
  page,
  request,
}) => {
  let release,
    count = 0
  const held = new Promise((resolve) => (release = resolve))
  await fixture(page, request, 'watch?v=' + first, {}, async () => {
    if (++count === 1) return { status: 403 }
    await held
    return { ok: true }
  })
  const host = page.locator('#yt-recs-companion')
  await click(page, 'Rate ▴')
  await click(page, 'Like')
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('[role=status]').textContent))
    .toContain('Permission missing')
  await expect(host).toBeVisible()
  await click(page, 'Like')
  await expect.poll(() => sent(page)).toEqual(['save_rate', 'save_rate'])
  await navigate(page, second)
  release()
  await expect(host).toBeVisible()
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('button').textContent))
    .toBe('Save to media-recs')
})
