import { test, expect } from '@playwright/test'

async function installScript(video, script) {
  await video.evaluate(() => {
    // Inspect the button in the closed shadow root without changing the script.
    const attach = Element.prototype.attachShadow
    Element.prototype.attachShadow = function (options) {
      const root = attach.call(this, options)
      if (this.id === 'yt-recs-companion')
        window.readButton = () => {
          const button = root.querySelector('button')
          return { text: button.textContent, disabled: button.disabled }
        }
      return root
    }
  })
  await video.addScriptTag({ content: script })
  return video.locator('#yt-recs-companion')
}

test('install from Library tools, pair, save, retry, navigate and revoke', async ({
  page,
  request,
  context,
  baseURL,
}) => {
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByText('Library tools', { exact: true }).click()
  const section = page.getByRole('region', { name: 'YouTube companion' })
  const link = section.getByRole('link', { name: 'Install userscript' })
  await expect(link).toHaveAttribute('href', '/assets/yt-recs.user.js')
  await section.getByLabel('Browser name').fill('Testing')
  await section.getByText('Create browser key').click()
  const token = await section.getByLabel('Browser key', { exact: true }).inputValue()
  expect(token).toMatch(new RegExp('^yt-recs\\.' + new URL(baseURL).port + '\\.'))
  await section.getByText('Hide key').click()
  const response = await request.get(await link.getAttribute('href'))
  expect(response.ok()).toBeTruthy()
  expect(response.headers()['content-type']).toContain('javascript')
  const script = await response.text()
  expect(script.startsWith('// ==UserScript==')).toBe(true)
  expect(script).not.toContain(token)
  expect(script).not.toContain('test-owner')

  // Run the exact served script with a userscript manager shim. Only the local
  // test app receives network calls. Do not fetch a live YouTube page.
  const video = await context.newPage()
  await video.route('**/*', (route) =>
    route.fulfill({
      contentType: 'text/html',
      body: '<ytd-watch-flexy video-id="YTtest00001"><ytd-watch-metadata><h1>Test lecture</h1></ytd-watch-metadata></ytd-watch-flexy>',
    }),
  )
  await video.goto('https://www.youtube.com/watch?v=YTtest00001&list=private&t=45')
  let offline = false
  const saves = []
  await video.exposeFunction('sendToOwner', async ({ url, method, headers, data }) => {
    expect(url).toBe(baseURL + '/companion/videos')
    expect(method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer ' + token)
    saves.push(JSON.parse(data))
    if (offline) return null
    const result = await request.post(url, {
      headers: { ...headers, Origin: 'https://www.youtube.com' },
      data,
    })
    return { status: result.status(), responseText: await result.text() }
  })
  await video.evaluate(() => {
    const storage = new Map()
    window.GM_getValue = (key, fallback) => storage.get(key) ?? fallback
    window.GM_setValue = (key, value) => storage.set(key, value)
    window.GM_registerMenuCommand = () => {}
    window.GM_xmlhttpRequest = async ({ url, method, headers, data, onload, onerror }) => {
      const response = await window.sendToOwner({ url, method, headers, data })
      if (response) onload(response)
      else onerror()
    }
  })
  const button = await installScript(video, script)
  const message = () => video.evaluate(() => window.readButton().text)
  const navigate = (url) =>
    video.evaluate((url) => {
      history.pushState({}, '', url)
      document.dispatchEvent(new Event('yt-navigate-finish'))
    }, url)
  await expect(button).toBeVisible()
  expect(saves).toEqual([])
  video.once('dialog', (d) => d.accept(token))
  await button.click()
  await expect.poll(message).toBe('✓ Saved to media-recs')
  expect(saves).toEqual([{ video_id: 'YTtest00001', title: 'Test lecture' }])
  await button.click()
  await expect.poll(message).toBe('✓ Already saved')
  await navigate('/watch?v=YTtest00001&v=YTtest00002')
  await expect(button).toHaveCount(0)
  await navigate('/shorts/YTtest00002')
  await expect.poll(message).toBe('Save to media-recs')
  offline = true
  await button.click()
  await expect.poll(message).toContain('Retry')
  offline = false
  await button.click()
  await expect.poll(message).toBe('✓ Saved to media-recs')
  expect(saves.at(-1)).toEqual({ video_id: 'YTtest00002', title: '' })
  await navigate('/')
  await expect(button).toHaveCount(0)
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.locator('article').filter({ hasText: 'Test lecture' })).toHaveCount(1)
  page.once('dialog', (d) => d.accept())
  await section.getByText('Revoke browser key').click()
  await expect(section.getByText('Revoke browser key')).toHaveCount(0)
  await navigate('/live/YTtest00003')
  await button.click()
  await expect.poll(message).toBe('Reconnect media-recs')
})

test('a stalled save expires even if the manager ignores timeout and replies late', async ({
  page,
  request,
}) => {
  const script = await (await request.get('/assets/yt-recs.user.js')).text()
  await page.route('**/*', (route) =>
    route.fulfill({ contentType: 'text/html', body: '<body></body>' }),
  )
  await page.goto('https://www.youtube.com/watch?v=YTtest00004')
  await page.clock.install({ time: new Date('2026-01-01T00:00:00Z') })
  await page.clock.pauseAt(new Date('2026-01-01T00:01:00Z'))
  await page.evaluate(() => {
    window.GM_getValue = () => 'yt-recs.18793.' + 'a'.repeat(43)
    window.GM_registerMenuCommand = () => {}
    window.requests = []
    window.aborts = 0
    window.GM_xmlhttpRequest = (options) => {
      window.requests.push(options)
      return {
        abort() {
          window.aborts++
          options.onabort()
        },
      }
    }
  })
  const button = await installScript(page, script)
  const state = () => page.evaluate(() => window.readButton())
  await button.click()
  await page.clock.fastForward(7999)
  expect(await state()).toEqual({ text: 'Saving…', disabled: true })
  await page.clock.fastForward(1)
  expect(await state()).toEqual({ text: 'Check media-recs is running · Retry', disabled: false })
  expect(await page.evaluate(() => window.aborts)).toBe(1)
  await button.click()
  await page.evaluate(() => window.requests[0].onload({ status: 401 }))
  expect(await state()).toEqual({ text: 'Saving…', disabled: true })
  await page.evaluate(() =>
    window.requests[1].onload({ status: 200, responseText: '{"inserted":true}' }),
  )
  await page.clock.fastForward(9000)
  expect(await state()).toEqual({ text: '✓ Saved to media-recs', disabled: false })
  expect(await page.evaluate(() => window.aborts)).toBe(1)
})

test('scoped menus, opt-in playback and queued search saves', async ({ page, request }) => {
  const script = await (await request.get('/assets/yt-recs.user.js')).text()
  await page.route('**/*', (route) =>
    route.fulfill({
      contentType: 'text/html',
      body: '<ytd-video-renderer><a id="video-title" href="/watch?v=YTtest00007">Offline test</a></ytd-video-renderer><ytd-watch-flexy video-id="YTtest00007"><video></video></ytd-watch-flexy>',
    }),
  )
  await page.goto('https://www.youtube.com/results?search_query=test')
  await page.evaluate(() => {
    const store = new Map([['browserKey', 'yt-recs.18793.' + 'x'.repeat(43)]])
    window.GM_getValue = (k, v) => store.get(k) ?? v
    window.GM_setValue = (k, v) => store.set(k, v)
    window.GM_deleteValue = (k) => store.delete(k)
    window.GM_listValues = () => Array.from(store.keys())
    window.commands = {}
    window.GM_registerMenuCommand = (label, fn) => (window.commands[label] = fn)
    window.confirm = () => true
    window.alert = (message) => {
      window.result = message
    }
    window.calls = []
    window.down = true
    window.GM_xmlhttpRequest = ({ data, onload, onerror }) => {
      window.calls.push(JSON.parse(data))
      if (window.down) return onerror()
      onload({
        status: 200,
        responseText: JSON.stringify({
          inserted: true,
          saved: true,
          rating: 'like',
          comment: 'hello',
          seconds: 37,
          revision: 4,
          item_id: 7,
        }),
      })
    }
  })
  const button = await installScript(page, script)
  const menu = (caption) =>
    page.evaluate((caption) => window.commands['media-recs · ' + caption](), caption)
  const calls = () => page.evaluate(() => window.calls)
  expect(await calls()).toEqual([])
  await menu('Queue offline saves locally')
  await page.locator('.yt-recs-card').click()
  await expect(page.locator('.yt-recs-card')).toHaveText('Queued offline')
  await page.evaluate(() => {
    window.down = false
  })
  await menu('Retry queued saves')
  await expect.poll(async () => (await calls()).length).toBe(2)
  expect((await calls())[1]).toEqual({ video_id: 'YTtest00007', title: 'Offline test' })
  await page.evaluate(() => {
    history.pushState({}, '', '/watch?v=YTtest00007')
    document.dispatchEvent(new Event('yt-navigate-finish'))
  })
  await expect(button).toBeVisible()
  await menu('Check saved status automatically')
  await expect.poll(() => page.evaluate(() => window.readButton().text)).toBe('✓ Already saved')
  await menu('Show rating and comment')
  expect(await page.evaluate(() => window.result)).toBe('like\nhello')
  await menu('Track playback position')
  await menu('Mark completed videos watched')
  await page.locator('video').evaluate((v) => {
    Object.defineProperty(v, 'duration', { value: 100 })
    v.currentTime = 15
    v.dispatchEvent(new Event('pause'))
  })
  await expect.poll(() => page.evaluate(() => window.readButton().text)).toContain('Choose Resume')
  expect((await calls()).filter((r) => r.action === 'progress')).toEqual([])
  await menu('Resume playback')
  expect(await page.locator('video').evaluate((v) => v.currentTime)).toBe(37)
  await page.locator('video').evaluate((v) => {
    v.dispatchEvent(new Event('pause'))
  })
  await expect
    .poll(async () => (await calls()).at(-1))
    .toMatchObject({ action: 'progress', seconds: 37 })
  await page.locator('video').evaluate((v) => {
    Object.defineProperty(v, 'ended', { value: true })
    v.dispatchEvent(new Event('ended'))
  })
  await expect
    .poll(async () => (await calls()).at(-1))
    .toMatchObject({ action: 'complete', item_id: 7, revision: 4 })
  expect((await calls()).at(-2)).toMatchObject({ action: 'progress', seconds: 37 })
})

test('active tab capture pairs, checks matches, retries a lost response and respects revocation', async ({
  page,
  request,
  context,
  baseURL,
  browserName,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  await page.goto('/')
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByText('Library tools', { exact: true }).click()
  const section = page.getByRole('region', { name: 'Browser capture' })
  await expect(section.getByRole('link', { name: 'Download extension' })).toHaveAttribute(
    'href',
    '/assets/media-capture.zip',
  )
  await section.getByLabel('Capture key name').fill('Desktop capture')
  await section.getByText('Create capture key').click()
  const token = await section.getByLabel('Capture key', { exact: true }).inputValue()
  expect(token.startsWith('media-capture.' + new URL(baseURL).port + '.')).toBe(true)
  await section.getByText('Hide capture key').click()

  // Run the packaged popup against the real test library. Simulate only
  // the tab, extension storage and extension request origin.
  let tab = { url: 'https://openlibrary.org/books/OL7373M', title: 'Browser capture fixture' }
  const popup = await context.newPage()
  await popup.exposeFunction('activeTab', () => [tab])
  await popup.addInitScript(() => {
    window.browser = {
      tabs: {
        query: (options) => (options.active && options.currentWindow ? window.activeTab() : []),
      },
      storage: {
        local: {
          get: (key) => ({ [key]: sessionStorage.getItem(key) }),
          set: (values) =>
            Object.entries(values).forEach(([key, value]) => sessionStorage.setItem(key, value)),
          remove: (key) => sessionStorage.removeItem(key),
        },
      },
    }
  })
  const origin =
    browserName === 'firefox'
      ? 'moz-extension://1b4cca70-0069-4f94-837a-08367cb61ff1'
      : 'chrome-extension://' + 'a'.repeat(32)
  const calls = []
  let dropReply = true
  await popup.route('**/capture/page', async (route) => {
    const req = route.request()
    expect(req.url()).toBe(baseURL + '/capture/page')
    const body = req.postDataJSON()
    calls.push(body)
    const result = await request.post(req.url(), {
      headers: { Authorization: req.headers().authorization, Origin: origin },
      data: body,
    })
    if (dropReply && body.action === 'save') {
      dropReply = false
      return route.abort()
    }
    await route.fulfill({ response: result })
  })
  await popup.goto('/assets/capture/popup.html')
  const key = popup.getByLabel('Capture key', { exact: true })
  await expect(key).toBeVisible()
  expect(calls).toEqual([])
  await key.fill(token)
  await popup.getByLabel('Remember this key').check()
  await popup.getByText('Pair and check page').click()
  const button = (name) => popup.getByRole('button', { name, exact: true })
  await expect(button('Book')).toHaveAttribute('aria-pressed', 'true')
  await expect(button('Save unrated')).toBeVisible()
  expect(calls).toEqual([{ action: 'preview', ...tab, media_type: 'book' }])
  await popup.getByLabel('Tags (optional').fill('Browser, Books')
  await button('In progress').click()
  await button('Save unrated').click()
  await expect(popup.getByRole('status')).toContainText('Nothing was queued')
  await button('Save unrated').click()
  await expect(popup.getByRole('status')).toContainText('Already saved')
  const itemLink = popup.getByRole('link', { name: /Open item/ })
  const id = Number((await itemLink.getAttribute('href')).split('/').pop())
  const saved = await (await request.get('/items/' + id, { headers })).json()
  expect(saved).toMatchObject({
    rating: null,
    status: 'in_progress',
    tags: ['Books', 'Browser'],
    identity: { openlibrary_edition: 'OL7373M' },
  })
  expect(calls).toHaveLength(3)
  tab = { ...tab, url: 'https://example.org/another-edition' }
  await popup.reload()
  await button('Book').click()
  await button('Check page').click()
  await expect(button('Save as a separate work')).toBeVisible()
  await expect(itemLink).toHaveAttribute('href', baseURL + '/#/item/' + id)
  const before = calls.length
  tab = { url: 'https://www.youtube.com/watch?v=abcdefghijk', title: 'Video' }
  await popup.reload()
  await expect(popup.getByRole('status')).toContainText('YouTube companion')
  expect(calls).toHaveLength(before)

  page.once('dialog', (dialog) => dialog.accept())
  await section.getByText('Revoke capture key').click()
  await expect(section.getByText('Revoke capture key')).toHaveCount(0)
  tab = { url: 'https://www.themoviedb.org/tv/101', title: 'A series' }
  await popup.reload()
  await expect(popup.getByRole('status')).toContainText('Key revoked')
  await expect(key).toBeVisible()
  await expect(button('Save unrated')).toHaveCount(0)
  expect(
    (await request.post('/bulk', { headers, data: { ids: [id], action: 'delete' } })).ok(),
  ).toBe(true)
})
