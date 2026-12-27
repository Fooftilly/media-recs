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
      const { browserKey, ...settings } = values
      window.store = { browserKey, 'optIns:initial': settings }
      window.commands = {}
      window.sent = []
      window.GM_getValue = (k, f) => window.store[k] ?? f
      window.GM_setValue = (k, v) => (window.store[k] = v)
      window.GM_registerMenuCommand = (n, fn) => (window.commands[n] = fn)
      window.realConfirm = window.confirm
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
  let point
  await expect
    .poll(async () => {
      point = await page.evaluate(async (label) => {
        const node = [...window.panelRoot.querySelectorAll('button')].find(
          (b) => b.textContent === label,
        )
        if (!node || node.disabled || !node.offsetWidth) return null
        node.scrollIntoView({ block: 'nearest' })
        // A longer status can resize the panel. Let its ResizeObserver reposition
        // the controls before taking coordinates inside the closed shadow root.
        await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
        const r = node.getBoundingClientRect()
        const x = r.x + r.width / 2,
          y = r.y + r.height / 2
        return !node.disabled && node.contains(window.panelRoot.elementFromPoint(x, y))
          ? { x, y }
          : null
      }, label)
      return point
    })
    .toBeTruthy()
  await page.mouse.click(point.x, point.y)
}

test('channel thumbnail save stays opposite Watch Later and does not open the link', async ({
  page,
  request,
}) => {
  await fixture(page, request, '@lab', {}, () => ({ inserted: true }))
  await page.evaluate((id) => {
    const item = document.createElement('ytd-rich-item-renderer')
    item.innerHTML = `<yt-lockup-view-model style="display:block;padding:12px;width:320px">
      <div style="position:relative">
        <a class="yt-lockup-view-model__content-image" href="/watch?v=${id}">
          <yt-thumbnail-view-model style="display:block;height:180px;background:#888"></yt-thumbnail-view-model>
        </a>
        <button style="position:absolute;right:4px;top:4px">Watch Later</button>
      </div>
      <h3><a href="/watch?v=${id}">Network talk</a></h3></yt-lockup-view-model>`
    item.addEventListener('click', () => (window.opened = true))
    document.querySelector('ytd-video-renderer').replaceWith(item)
  }, second)
  const thumbnail = page.locator('yt-thumbnail-view-model')
  const button = page.getByRole('button', { name: 'Save to media-recs' })
  const before = await page.locator('h3').boundingBox()
  await expect(button).toHaveCSS('opacity', '0')
  await thumbnail.hover()
  await expect(button).toHaveCSS('opacity', '1')
  await expect(button).toHaveAttribute('title', 'Save to media-recs')
  await expect(button.locator('svg')).toBeVisible()
  await expect(page.locator('a .yt-recs-card')).toHaveCount(0)
  const box = await thumbnail.boundingBox()
  expect(await button.boundingBox()).toEqual({ x: box.x + 4, y: box.y + 4, width: 32, height: 32 })
  expect(await page.locator('h3').boundingBox()).toEqual(before)
  await button.click()
  await expect(page.locator('.yt-recs-card')).toHaveAccessibleName('✓ Saved to media-recs')
  expect(await page.evaluate(() => window.opened)).toBeFalsy()
  expect(await page.evaluate(() => window.sent)).toEqual([
    { video_id: second, title: 'Network talk', key: 'Bearer ' + original },
  ])
  await page.getByRole('button', { name: 'Watch Later' }).click()
  expect(await page.evaluate(() => window.opened)).toBe(true)
})

function disableCssAnchors() {
  const supports = CSS.supports.bind(CSS)
  CSS.supports = (...args) => !args[0].startsWith('anchor-scope') && supports(...args)
}

for (const fallback of [false, true]) {
  test(
    'bookmark follows a padded horizontal thumbnail in RTL and LTR' +
      (fallback ? ' without CSS anchors' : ''),
    async ({ page, request }) => {
      if (fallback) await page.addInitScript(disableCssAnchors)
      await fixture(page, request, 'results?search_query=linux', {}, () => ({ inserted: true }))
      await page.setViewportSize({ width: 1200, height: 700 })
      await page.addStyleTag({
        content:
          '@media (max-width: 1000px) { yt-lockup-view-model > div { justify-content: flex-end } }',
      })
      await page.evaluate((id) => {
        const item = document.createElement('yt-lockup-view-model')
        item.innerHTML = `<div dir="rtl" style="display:flex;width:640px;padding:13px 20px;border:2px solid">
        <a class="yt-lockup-view-model__content-image" style="width:240px;height:135px" href="/watch?v=${id}"></a>
        <h3>Network talk</h3>
      </div>`
        document.querySelector('ytd-video-renderer').replaceWith(item)
      }, second)
      const row = page.locator('yt-lockup-view-model > div')
      const thumbnail = row.locator('a')
      const button = row.locator('button.yt-recs-card')
      await expect(button).toHaveCount(1)
      await expect(row.locator('a button')).toHaveCount(0)
      async function checkPosition() {
        const box = await thumbnail.boundingBox()
        await expect.poll(() => button.boundingBox()).toMatchObject({ x: box.x + 4, y: box.y + 4 })
      }
      await checkPosition()
      // YouTube redraws these same nodes with fresh class lists.
      await thumbnail.evaluate((node) => {
        node.className = 'yt-lockup-view-model__content-image refreshed'
        node.parentElement.className = 'yt-lockup-view-model--horizontal refreshed'
      })
      await checkPosition()
      await row.evaluate((node) => (node.style.width = '480px'))
      await checkPosition()
      await row.evaluate((node) => node.removeAttribute('dir'))
      await checkPosition()
      // A media query moves the link without resizing either observed box.
      const originalRow = await row.boundingBox()
      const originalImage = await thumbnail.boundingBox()
      await page.setViewportSize({ width: 900, height: 700 })
      expect(await row.boundingBox()).toEqual(originalRow)
      const moved = await thumbnail.boundingBox()
      expect(moved.x).toBeGreaterThan(originalImage.x)
      expect(moved).toEqual({ ...originalImage, x: moved.x })
      await checkPosition()
      // YouTube can also move the thumbnail by changing only the row's layout.
      await row.evaluate((node) => (node.style.justifyContent = 'center'))
      await checkPosition()
      const centered = await thumbnail.boundingBox()
      await page.evaluate(() => (document.documentElement.dir = 'rtl'))
      expect((await thumbnail.boundingBox()).x).not.toBe(centered.x)
      await checkPosition()
      await thumbnail.hover()
      await button.click()
      expect(await page.evaluate(() => window.sent.map((item) => item.video_id))).toEqual([second])
    },
  )
}

test('fallback watches offscreen thumbnails but releases removed cards on navigation', async ({
  page,
  request,
}) => {
  await page.addInitScript(disableCssAnchors)
  await page.addInitScript(() => {
    window.watched = new Set()
    window.IntersectionObserver = class extends IntersectionObserver {
      observe(node) {
        window.watched.add(this)
        super.observe(node)
      }
      disconnect() {
        window.watched.delete(this)
        super.disconnect()
      }
    }
  })
  await fixture(page, request, '@lab/videos')
  await page.evaluate((id) => {
    document.body.style.height = '3000px'
    const row = document.createElement('yt-lockup-view-model')
    row.style.cssText = 'display:flex;width:500px'
    row.innerHTML = `<a id="thumbnail" href="/watch?v=${id}" style="width:200px;height:120px"></a>`
    document.querySelector('ytd-video-renderer').replaceWith(row)
  }, first)
  const count = () => page.evaluate(() => window.watched.size)
  await expect.poll(count).toBe(1)
  const thumbnail = page.locator('#thumbnail')
  await page.evaluate(() => window.scrollTo(0, 1500))
  await expect(thumbnail).not.toBeInViewport()
  expect(await count()).toBe(1)
  await page.evaluate((id) => {
    history.pushState({}, '', '/watch?v=' + id)
    document.querySelector('yt-lockup-view-model').remove()
  }, first)
  await expect.poll(count).toBe(0)
})

test('search thumbnail save supports keyboard focus and recycled video cards', async ({
  page,
  request,
}) => {
  await fixture(page, request, 'results?search_query=linux', {}, () => ({ inserted: true }))
  await page.evaluate((id) => {
    const thumb = document.createElement('ytd-thumbnail')
    thumb.style.cssText = 'display:block;width:240px;height:135px'
    thumb.innerHTML = `<a id="thumbnail" href="/watch?v=${id}">Preview</a>`
    document.querySelector('ytd-video-renderer').prepend(thumb)
  }, first)
  const button = page.locator('ytd-thumbnail > .yt-recs-card')
  await expect(button).toHaveCount(1)
  await page.locator('#thumbnail').focus()
  await page.keyboard.press('Tab')
  await expect(button).toBeFocused()
  await expect(button).toHaveCSS('opacity', '1')
  await page.keyboard.press('Enter')
  await expect(button).toHaveAccessibleName('✓ Saved to media-recs')
  await page.evaluate((id) => {
    for (const link of document.querySelectorAll('a')) link.href = '/watch?v=' + id
  }, second)
  await expect(button).toHaveAccessibleName('Save to media-recs')
  await page.locator('ytd-thumbnail').hover()
  await button.click()
  expect(await page.evaluate(() => window.sent.map((item) => item.video_id))).toEqual([
    first,
    second,
  ])
})

test('replacing a thumbnail keeps an in-flight save on the same card', async ({
  page,
  request,
}) => {
  let release
  const held = new Promise((resolve) => (release = resolve))
  await fixture(page, request, '@lab/videos', {}, async () => {
    await held
    return { inserted: true }
  })
  await page.locator('ytd-video-renderer').evaluate((card) => {
    const thumb = document.createElement('ytd-thumbnail')
    thumb.style.cssText = 'display:block;width:240px;height:135px'
    card.prepend(thumb)
  })
  const button = page.locator('ytd-thumbnail > .yt-recs-card')
  await page.locator('ytd-thumbnail').hover()
  await button.click()
  await expect(button).toBeDisabled()
  await page.locator('ytd-thumbnail').evaluate((thumb) => thumb.replaceWith(thumb.cloneNode(false)))
  release()
  await expect(button).toHaveAccessibleName('✓ Saved to media-recs')
  await expect(page.locator('.yt-recs-card')).toHaveCount(1)
  expect(await sent(page)).toEqual(['save'])
})

for (const [status, nextId, expected] of [
  [200, first, '✓ Saved to media-recs'],
  [401, first, 'Reconnect media-recs · Retry'],
  [200, second, 'Save to media-recs'],
]) {
  test(`save finishing during a missing href returns ${expected}`, async ({ page, request }) => {
    await fixture(page, request, '@lab/videos')
    await page.evaluate((id) => {
      document.querySelector('ytd-video-renderer').innerHTML =
        `<a id="thumbnail" style="display:block;width:240px;height:135px" href="/watch?v=${id}"></a><h3>Talk</h3>`
      window.GM_xmlhttpRequest = ({ onload, data }) => {
        window.sent.push(JSON.parse(data))
        window.finishSave = onload
      }
    }, first)
    const button = page.locator('.yt-recs-card')
    await page.locator('#thumbnail').hover()
    await expect(button).toHaveCSS('position', 'absolute')
    await button.click()
    await expect(button).toBeDisabled()
    await page.evaluate(
      async ({ status, nextId }) => {
        const link = document.querySelector('#thumbnail')
        link.removeAttribute('href')
        window.finishSave({ status, responseText: '{"inserted":true}' })
        // Let the save settle before the next debounced card scan.
        await new Promise((resolve) => setTimeout(resolve, 0))
        link.href = '/watch?v=' + nextId
      },
      { status, nextId },
    )
    await expect(button).toHaveAttribute('data-id', nextId)
    await expect(button).toHaveAccessibleName(expected)
    await expect(button).toBeEnabled()
    expect(await page.evaluate(() => window.sent.map((item) => item.video_id))).toEqual([first])
  })
}

test.describe('touchscreen', () => {
  test.use({ hasTouch: true, isMobile: true })
  test('thumbnail save is visible and works on the first tap', async ({ page, request }) => {
    await fixture(page, request, '@lab/videos', {}, () => ({ inserted: false }))
    await page.evaluate((id) => {
      const item = document.createElement('ytm-video-with-context-renderer')
      item.style.display = 'block'
      item.innerHTML = `<a class="media-item-thumbnail-container" style="display:block;width:280px;height:160px" href="/watch?v=${id}"></a><h3>Talk</h3>`
      document.querySelector('ytd-video-renderer').replaceWith(item)
    }, first)
    const button = page.locator('ytm-video-with-context-renderer .yt-recs-card')
    await expect(button).toHaveCSS('opacity', '1')
    const box = await page.locator('.media-item-thumbnail-container').boundingBox()
    expect(await button.boundingBox()).toMatchObject({ x: box.x + 4, y: box.y + 4 })
    await button.tap()
    await expect(button).toHaveAccessibleName('✓ Already saved')
    expect(await sent(page)).toEqual(['save'])
  })
})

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
      ? {
          seconds: headers.Authorization === 'Bearer ' + original ? 0 : 900,
          item_id: 1,
          revision: 0,
        }
      : { ok: true, item_id: 1, revision: 1 },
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
for (const redraw of [null, 'Show video controls', 'Mark completed videos watched']) {
  test(
    'restart waits for a pending automatic update after ' + (redraw || 'pause'),
    async ({ page, request }) => {
      let release
      const held = new Promise((resolve) => (release = resolve))
      await fixture(page, request, 'watch?v=' + first, { progress: true }, async ({ body }) => {
        if (body.action === 'resume') return { seconds: 0, revision: 0, item_id: 1 }
        if (body.seconds === 930) await held
        return { ok: true, item_id: 1, revision: body.revision + 1 }
      })
      await pause(page, 930)
      await expect.poll(() => sent(page)).toEqual(['resume', 'progress'])
      if (redraw) await menu(page, redraw)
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
    },
  )
}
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
  const opacity = () =>
    page.evaluate(() => getComputedStyle(window.panelRoot.querySelector('.ratings button')).opacity)
  expect(await opacity()).toBe('1')
  await click(page, 'Like')
  await expect.poll(() => sent(page)).toEqual(['save_rate', 'save_rate'])
  expect(await opacity()).toBe('0.65')
  await navigate(page, second)
  release()
  await expect(host).toBeVisible()
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('button').textContent))
    .toBe('Save to media-recs')
})

const finish = (page) =>
  page.locator('video').evaluate((node) => {
    Object.defineProperty(node, 'ended', { value: true })
    node.dispatchEvent(new Event('ended'))
  })

for (const rates of [false, true]) {
  test(
    'tracking an unsaved video waits until it is ' + (rates ? 'rated' : 'saved'),
    async ({ page, request }) => {
      let exists = false
      await page.clock.install()
      await fixture(page, request, 'watch?v=' + first, { progress: true }, ({ body }) => {
        if (!body.action || body.action === 'save_rate') {
          exists = true
          return { inserted: true, ok: true }
        }
        if (!exists) return { status: 404 }
        return { ok: true, seconds: 0, item_id: 1, revision: 0 }
      })
      await page.locator('video').evaluate((node) => (node.currentTime = 15))
      const ticks = async (count) => {
        for (let i = 0; i < count; i++) {
          await page.clock.runFor(15000)
          await page.evaluate(() => window.reply({ body: { action: 'settle' } }))
        }
      }
      await ticks(4)
      expect(await sent(page)).toEqual(['resume'])
      // The video can also be saved outside this page, so look again now and then.
      await ticks(20)
      expect(await sent(page)).toEqual(['resume', 'resume'])
      if (rates) {
        await page.evaluate(() => (window.prompt = () => 'like'))
        await menu(page, 'Rate video')
      } else {
        const box = await page.locator('#yt-recs-companion').evaluate(() => {
          const r = window.panelRoot.querySelector('button').getBoundingClientRect()
          return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
        })
        await page.mouse.click(box.x, box.y)
      }
      await ticks(1)
      await expect
        .poll(() => sent(page))
        .toEqual(['resume', 'resume', rates ? 'save_rate' : 'save', 'resume', 'progress'])
    },
  )
}

test('tracking stops asking after the video is deleted, but its end still checks', async ({
  page,
  request,
}) => {
  await page.clock.install()
  await fixture(page, request, 'watch?v=' + first, { progress: true }, ({ body }) =>
    body.action === 'resume' ? { seconds: 0, item_id: 1, revision: 0 } : { status: 404 },
  )
  await pause(page, 15)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress'])
  await page.evaluate(() => window.reply({ body: { action: 'resume' } }))
  await pause(page, 30)
  await pause(page, 45)
  expect(await sent(page)).toEqual(['resume', 'progress'])
  await finish(page)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress', 'progress'])
})

for (const seconds of [50, 0]) {
  test(
    'auto-advance preserves completion while writing position ' + seconds,
    async ({ page, request }) => {
      let release
      const held = new Promise((resolve) => (release = resolve))
      await fixture(
        page,
        request,
        'watch?v=' + first,
        { progress: true, watched: true },
        async ({ body }) => {
          if (body.seconds === seconds || (!seconds && body.action === 'resume')) await held
          if (body.action === 'resume') return { seconds: 0, revision: 0, item_id: 1 }
          return { ok: true, item_id: 1, revision: body.revision + 1 }
        },
      )
      if (seconds) {
        await pause(page, seconds)
        await expect.poll(() => sent(page)).toEqual(['resume', 'progress'])
      }
      await finish(page)
      await expect.poll(() => sent(page)).toEqual(seconds ? ['resume', 'progress'] : ['resume'])
      await navigate(page, second)
      release()
      await expect.poll(() => sent(page)).toContain('complete')
      expect(await sent(page)).toEqual(
        seconds ? ['resume', 'progress', 'complete'] : ['resume', 'complete'],
      )
      expect(await page.evaluate(() => window.sent.at(-1))).toMatchObject({
        video_id: first,
        action: 'complete',
        item_id: 1,
        revision: seconds ? 1 : 0,
        key: 'Bearer ' + original,
      })
    },
  )
}

test('a second tab changing libraries invalidates an open tag draft before the next poll', async ({
  page,
  request,
  context,
}) => {
  await page.addInitScript(() => {
    const interval = window.setInterval
    window.setInterval = (fn, delay, ...args) => (delay === 1000 ? 0 : interval(fn, delay, ...args))
  })
  await fixture(page, request, 'watch?v=' + first)
  const other = await context.newPage()
  await other.route('**/*', (r) => r.fulfill({ contentType: 'text/html', body: '<body></body>' }))
  await other.goto('https://www.youtube.com/')
  await page.evaluate(() => {
    const read = window.GM_getValue
    window.GM_getValue = (k, f) =>
      k === 'browserKey' ? localStorage.getItem('testPairing') || read(k, f) : read(k, f)
  })
  await click(page, 'Rate ▴')
  await page.evaluate(() => window.panelRoot.querySelector('input').focus())
  await page.keyboard.type('private draft')
  await other.evaluate((key) => localStorage.setItem('testPairing', key), replacement)
  // Browsers copy localStorage to other tabs a moment later. The poll itself stays off.
  await expect
    .poll(() => page.evaluate(() => localStorage.getItem('testPairing')))
    .toBe(replacement)
  await page.keyboard.press('Enter')
  expect(await sent(page)).not.toContain('tag')
  expect(await page.evaluate(() => window.panelRoot.querySelector('input').value)).toBe('')
  await click(page, 'Rate ▴')
  await click(page, 'Like')
  expect(await page.evaluate(() => window.sent.at(-1))).toMatchObject({
    key: 'Bearer ' + replacement,
    action: 'save_rate',
  })
})

test('a new user can pair while submitting a panel rating', async ({ page, request }) => {
  await fixture(page, request, 'watch?v=' + first, { browserKey: '' })
  await click(page, 'Rate ▴')
  page.once('dialog', (d) => d.accept(original))
  await click(page, 'Like')
  await expect.poll(() => sent(page)).toEqual(['save_rate'])
})

for (const change of ['unpair', 'opt out']) {
  test('pending completion respects ' + change, async ({ page, request }) => {
    let release
    const held = new Promise((resolve) => (release = resolve))
    await fixture(
      page,
      request,
      'watch?v=' + first,
      { progress: true, watched: true },
      async ({ body }) => {
        await held
        if (body.action === 'resume') return { seconds: 0, revision: 0, item_id: 1 }
        return { ok: true, item_id: 1, revision: 1 }
      },
    )
    await page.evaluate(() => {
      const send = window.GM_xmlhttpRequest
      window.GM_xmlhttpRequest = async (options) => {
        await send(options)
        if (JSON.parse(options.data).action === 'resume')
          setTimeout(() => (window.finished = true), 0)
      }
    })
    await finish(page)
    await expect.poll(() => sent(page)).toEqual(['resume'])
    await page.evaluate((change) => {
      if (change === 'unpair') window.store.browserKey = ''
      else window.store['optIns:initial'].watched = false
    }, change)
    release()
    await expect.poll(() => page.evaluate(() => window.finished)).toBe(true)
    expect(await sent(page)).toEqual(change === 'unpair' ? ['resume'] : ['resume', 'progress'])
  })
}

test('a timed-out write delivered after Restart cannot restore the old position', async ({
  page,
  request,
}) => {
  const issued = await request.post('/companion/keys', {
    headers: { Authorization: 'Bearer test-owner' },
    data: { name: 'Restart test', scopes: ['progress'] },
  })
  expect(issued.ok()).toBeTruthy()
  const { token } = await issued.json()
  const headers = { Authorization: 'Bearer ' + token, Origin: 'https://www.youtube.com' }
  const saved = await request.post('/companion/videos', { headers, data: { video_id: first } })
  expect(saved.ok()).toBeTruthy()
  const post = (data) => request.post('/companion/action', { headers, data })
  await fixture(
    page,
    request,
    'watch?v=' + first,
    { browserKey: token, progress: true },
    async ({ body }) => {
      const response = await post(body)
      return { ...(await response.json()), status: response.status() }
    },
  )
  await page.evaluate(() => {
    const send = window.GM_xmlhttpRequest
    window.GM_xmlhttpRequest = (options) => {
      const payload = JSON.parse(options.data)
      if (payload.seconds !== 930) return send(options)
      // The manager stops waiting but the owner can still receive this request.
      window.late = payload
      options.ontimeout()
    }
  })
  await pause(page, 930)
  await expect.poll(() => page.evaluate(() => window.late?.seconds)).toBe(930)
  await menu(page, 'Restart playback')
  expect(await page.locator('video').evaluate((node) => node.currentTime)).toBe(0)
  const delayed = await post(await page.evaluate(() => window.late))
  const read = async () =>
    (await (await post({ action: 'resume', video_id: first })).json()).seconds
  expect(await read()).toBe(0)
  expect(delayed.status()).toBe(409)
  await pause(page, 12)
  await expect.poll(read).toBe(12)
})

test('two tabs reject delayed completion and restart, then resume from a cleared position', async ({
  page,
  request,
  context,
}) => {
  const issued = await request.post('/companion/keys', {
    headers: { Authorization: 'Bearer test-owner' },
    data: { name: 'Parallel playback', scopes: ['progress'] },
  })
  expect(issued.ok()).toBeTruthy()
  const { token } = await issued.json()
  const headers = { Authorization: 'Bearer ' + token, Origin: 'https://www.youtube.com' }
  expect(
    (await request.post('/companion/videos', { headers, data: { video_id: first } })).ok(),
  ).toBeTruthy()
  const post = (data) => request.post('/companion/action', { headers, data })
  const read = async () => await (await post({ action: 'resume', video_id: first })).json()
  const other = await context.newPage()
  for (const tab of [page, other]) {
    await fixture(
      tab,
      request,
      'watch?v=' + first,
      { browserKey: token, progress: true },
      async ({ body }) => {
        const response = await post(body)
        return { ...(await response.json()), status: response.status() }
      },
    )
    await menu(tab, 'Resume playback')
  }
  await page.evaluate(() => {
    const send = window.GM_xmlhttpRequest
    window.delayed = []
    window.GM_xmlhttpRequest = (options) => {
      const body = JSON.parse(options.data)
      if (body.seconds !== 0) return send(options)
      window.delayed.push(body)
      options.ontimeout()
    }
  })
  const baseline = await read()
  await menu(page, 'Restart playback')
  await finish(page)
  await expect.poll(() => page.evaluate(() => window.delayed.length)).toBe(2)
  await pause(other, 975)
  await expect
    .poll(read)
    .toEqual({ seconds: 975, item_id: baseline.item_id, revision: baseline.revision + 1 })
  for (const reset of await page.evaluate(() => window.delayed)) {
    expect(reset.revision).toBe(baseline.revision)
    expect((await post(reset)).status()).toBe(409)
  }
  expect((await read()).seconds).toBe(975)
  await menu(other, 'Restart playback')
  expect((await read()).seconds).toBe(0)
  await page.locator('video').evaluate((node) => node.replaceWith(node.cloneNode(true)))
  await page
    .locator('video')
    .evaluate((node) => Object.defineProperty(node, 'duration', { value: 1200 }))
  await pause(page, 35)
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('button').textContent))
    .toContain('Position changed')
  await menu(page, 'Resume playback')
  expect(await page.locator('video').evaluate((node) => node.currentTime)).toBe(35)
  await pause(page, 55)
  await expect.poll(async () => (await read()).seconds).toBe(55)
})

for (const [delayed, sameKey] of [
  [false, false],
  [true, false],
  [false, true],
  [true, true],
]) {
  test(
    'switching libraries resets ' +
      (delayed ? 'pending' : 'saved') +
      ' result cards' +
      (sameKey ? ' on reconnection' : ''),
    async ({ page, request }) => {
      let release
      const held = new Promise((resolve) => (release = resolve))
      await fixture(page, request, 'results?search_query=linux', {}, async ({ headers }) => {
        if (delayed && headers.Authorization === 'Bearer ' + original) await held
        return { inserted: true }
      })
      const button = page.locator('.yt-recs-card')
      const label = await button.innerText()
      await button.click()
      if (delayed) await expect(button).toBeDisabled()
      else await expect(button).toContainText('✓ Saved')
      const nextKey = sameKey ? original : replacement
      await page.evaluate(
        ({ key, sameKey }) => {
          window.store.browserKey = key
          if (sameKey) window.store.pairingId = 'reconnected'
        },
        { key: nextKey, sameKey },
      )
      release()
      await expect(button).toBeEnabled()
      await expect(button).toHaveText(label)
      await button.click()
      await expect(button).toContainText('✓ Saved')
      expect(await page.evaluate(() => window.sent.map((r) => r.key))).toEqual([
        'Bearer ' + original,
        'Bearer ' + nextKey,
      ])
      expect(await sent(page)).toEqual(['save', 'save'])
    },
  )
}

async function shareStorage(tab) {
  // Shared userscript storage, with synchronous reads and writes in each tab.
  await tab.evaluate(() => {
    window.GM_getValue = (k, fallback) =>
      JSON.parse(localStorage.getItem(k)) ?? window.store[k] ?? fallback
    window.GM_setValue = (k, v) => localStorage.setItem(k, JSON.stringify(v))
    window.GM_listValues = () => Object.keys(localStorage)
    window.currentSettings = () =>
      window.GM_getValue('optIns:' + window.GM_getValue('pairingId', 'initial'), {})
    window.GM_deleteValue = (k) => localStorage.removeItem(k)
  })
}

for (const option of ['Track playback position', 'Queue offline saves locally']) {
  test(
    'a stale confirmation cannot change another library · ' + option,
    async ({ page, request, context }) => {
      const other = await context.newPage()
      for (const tab of [page, other]) {
        await fixture(tab, request, 'watch?v=' + first)
        await shareStorage(tab)
      }
      const offline = option === 'Queue offline saves locally'
      if (offline) await menu(page, option)
      await page.evaluate(() => {
        window.confirm = window.realConfirm
      })
      const dialog = page.waitForEvent('dialog')
      const pending = menu(page, option)
      const confirmation = await dialog
      try {
        await other.evaluate((key) => {
          window.prompt = () => key
          window.commands['Connect media-recs']()
        }, replacement)
        if (offline) {
          await menu(other, option)
          await other.evaluate(() => {
            const id = window.currentSettings().queueId
            window.queueSlot = 'pending:' + id + ':ytPanel0001'
            window.GM_setValue(window.queueSlot, { video_id: 'ytPanel0001', title: 'Queued' })
          })
        }
      } finally {
        await confirmation.accept()
        await pending
      }
      if (offline) {
        expect(
          await other.evaluate(() => window.GM_getValue(window.queueSlot, null)),
        ).toMatchObject({ title: 'Queued' })
        expect(await other.evaluate(() => window.currentSettings().offline)).toBe(true)
      } else {
        await pause(page, 35)
        expect(await sent(page)).toEqual([])
        expect(await other.evaluate(() => window.currentSettings().progress === true)).toBe(false)
      }
      expect(await other.evaluate(() => window.GM_getValue('browserKey'))).toBe(replacement)
    },
  )
}

test('switching away and back invalidates a pending confirmation even for the same key', async ({
  page,
  request,
}) => {
  await fixture(page, request, 'watch?v=' + first)
  await page.evaluate(
    ({ original, replacement }) => {
      window.confirm = () => {
        for (const key of [replacement, original]) {
          window.prompt = () => key
          window.commands['Connect media-recs']()
        }
        return true
      }
    },
    { original, replacement },
  )
  await menu(page, 'Track playback position')
  expect(await page.evaluate(() => window.notice)).toContain('changed')
  await pause(page, 35)
  expect(await sent(page)).toEqual([])
})

for (const change of ['library', 'pairing', 'video']) {
  test(
    'restart cancels if confirmation outlives the current ' + change,
    async ({ page, request }) => {
      await fixture(page, request, 'watch?v=' + first, {}, () => ({
        item_id: 1,
        revision: 3,
        seconds: 90,
      }))
      await page.evaluate(
        ({ change, replacement, second }) => {
          document.querySelector('video').currentTime = 90
          window.confirm = () => {
            if (change === 'library') window.store.browserKey = replacement
            if (change === 'pairing') window.store.pairingId = 'reconnected'
            if (change === 'video') history.pushState({}, '', '/watch?v=' + second)
            return true
          }
        },
        { change, replacement, second },
      )
      await menu(page, 'Restart playback')
      expect(await sent(page)).toEqual(['resume'])
      expect(await page.locator('video').evaluate((node) => node.currentTime)).toBe(90)
    },
  )
}

test('deferred completion cannot cross a new pairing with the same library key', async ({
  page,
  request,
  context,
}) => {
  let release
  const held = new Promise((resolve) => (release = resolve))
  const other = await context.newPage()
  for (const tab of [page, other]) {
    await fixture(tab, request, 'watch?v=' + first, {}, async ({ body }) => {
      if (body.action === 'resume') return { seconds: 0, revision: 0, item_id: 1 }
      if (body.seconds === 50) await held
      return { ok: true, revision: body.revision + 1 }
    })
    await shareStorage(tab)
  }
  async function enablePlayback() {
    await menu(other, 'Track playback position')
    await menu(other, 'Mark completed videos watched')
  }
  await enablePlayback()
  await page.evaluate(() => {
    const send = window.GM_xmlhttpRequest
    window.GM_xmlhttpRequest = async (options) => {
      await send(options)
      if (JSON.parse(options.data).seconds === 50) setTimeout(() => (window.finished = true), 0)
    }
  })
  await pause(page, 50)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress'])
  await finish(page)
  try {
    await other.evaluate(
      (keys) => {
        for (const key of keys) {
          window.prompt = () => key
          window.commands['Connect media-recs']()
        }
      },
      [replacement, original],
    )
    await enablePlayback()
  } finally {
    release()
  }
  await expect.poll(() => page.evaluate(() => window.finished)).toBe(true)
  expect(await sent(page)).toEqual(['resume', 'progress'])
  // A new event must resolve its own position before submitting completion.
  await finish(page)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress', 'resume', 'complete'])
})

test('a deferred end cannot mark a replacement watched after a stale reset', async ({
  page,
  request,
}) => {
  let release
  const held = new Promise((resolve) => (release = resolve))
  await fixture(
    page,
    request,
    'watch?v=' + first,
    { progress: true, watched: true },
    async ({ body }) => {
      if (body.action === 'resume') return { item_id: 1, revision: 6, seconds: 0 }
      if (body.seconds === 50) {
        await held
        return { ok: true, item_id: 1, revision: 7 }
      }
      return { status: 409 }
    },
  )
  await pause(page, 50)
  await expect.poll(() => sent(page)).toEqual(['resume', 'progress'])
  await finish(page)
  release()
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('button').textContent))
    .toContain('Position changed')
  expect(await sent(page)).toEqual(['resume', 'progress', 'complete'])
  expect(await page.evaluate(() => window.sent.at(-1))).toMatchObject({
    action: 'complete',
    item_id: 1,
    revision: 7,
  })
})

test('watched-only completion uses a saved target without reading progress', async ({
  page,
  request,
}) => {
  await fixture(page, request, 'watch?v=' + first, { watched: true }, () => ({
    item_id: 4,
    revision: 3,
  }))
  await finish(page)
  await expect.poll(() => sent(page)).toEqual(['watch_target', 'complete'])
  expect(await page.evaluate(() => window.sent.at(-1))).toMatchObject({
    item_id: 4,
    revision: 3,
  })
})

test('a missing watched grant still allows the authorized progress reset', async ({
  page,
  request,
}) => {
  await fixture(
    page,
    request,
    'watch?v=' + first,
    { progress: true, watched: true },
    ({ body }) => {
      if (body.action === 'resume') return { seconds: 0, revision: 0, item_id: 4 }
      if (body.action === 'complete') return { status: 403 }
      return { ok: true, item_id: 4, revision: 1 }
    },
  )
  await finish(page)
  await expect.poll(() => sent(page)).toEqual(['resume', 'complete', 'progress'])
  expect(await page.evaluate(() => window.sent.at(-1))).toMatchObject({
    item_id: 4,
    revision: 0,
    seconds: 0,
  })
})

test('automatic completion preserves an unresolved resume position', async ({ page, request }) => {
  await fixture(page, request, 'watch?v=' + first, { progress: true, watched: true }, () => ({
    seconds: 900,
    revision: 6,
    item_id: 1,
  }))
  await finish(page)
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('button').textContent))
    .toContain('Choose Resume')
  expect(await sent(page)).toEqual(['resume'])
})

test('a watched-only key completes while a progress lookup is denied', async ({
  page,
  request,
}) => {
  const owner = { Authorization: 'Bearer test-owner' }
  const issued = await request.post('/companion/keys', {
    headers: owner,
    data: { name: 'Overlapping completion', scopes: ['watched'] },
  })
  expect(issued.ok()).toBeTruthy()
  const { token } = await issued.json()
  const headers = { Authorization: 'Bearer ' + token, Origin: 'https://www.youtube.com' }
  expect(
    (await request.post('/companion/videos', { headers, data: { video_id: first } })).ok(),
  ).toBeTruthy()
  const status = async () =>
    (await (await request.get('/page?query=' + first, { headers: owner })).json()).items[0].status
  expect(await status()).toBe('pending')
  let release
  const held = new Promise((resolve) => (release = resolve))
  const responses = []
  await fixture(
    page,
    request,
    'watch?v=' + first,
    { browserKey: token, progress: true, watched: true },
    async ({ body }) => {
      const response = await request.post('/companion/action', { headers, data: body })
      responses.push([body.action, response.status()])
      if (body.action === 'resume') await held
      return response.ok() ? await response.json() : { status: response.status() }
    },
  )
  await pause(page, 99)
  await expect.poll(() => responses).toEqual([['resume', 403]])
  await finish(page)
  try {
    await expect
      .poll(() => responses)
      .toEqual([
        ['resume', 403],
        ['watch_target', 200],
      ])
    await navigate(page, second)
  } finally {
    release()
  }
  await expect.poll(() => responses.at(-1)).toEqual(['complete', 200])
  await expect.poll(status).toBe('watched')
  expect(await sent(page)).toEqual(['resume', 'watch_target', 'complete'])
  expect(await page.evaluate(() => window.sent.at(-1).video_id)).toBe(first)
})

for (const outcome of [409, 'network failure', 'replaced', 'opted out']) {
  test(
    'overlapping completion keeps the original target and stops on ' + outcome,
    async ({ page, request }) => {
      let release
      const held = new Promise((resolve) => (release = resolve))
      await fixture(
        page,
        request,
        'watch?v=' + first,
        { progress: true, watched: true },
        async ({ body }) => {
          if (body.action === 'resume') {
            await held
            if (outcome === 'network failure') return null
            return { status: outcome === 409 ? 409 : 403 }
          }
          if (body.action === 'watch_target') return { item_id: 1, revision: 6 }
          return { status: 409 }
        },
      )
      await page.evaluate(() => {
        const send = window.GM_xmlhttpRequest
        window.GM_xmlhttpRequest = async (options) => {
          await send(options)
          if (JSON.parse(options.data).action === 'resume')
            setTimeout(() => (window.finished = true), 0)
        }
      })
      await pause(page, 99)
      await finish(page)
      try {
        await expect.poll(() => sent(page)).toEqual(['resume', 'watch_target'])
        if (outcome === 'opted out')
          await page.evaluate(() => (window.store['optIns:initial'].watched = false))
      } finally {
        release()
      }
      await expect.poll(() => page.evaluate(() => window.finished)).toBe(true)
      if (outcome === 'replaced') {
        await expect
          .poll(() => page.evaluate(() => window.panelRoot.querySelector('button').textContent))
          .toContain('Position changed')
        expect(await sent(page)).toEqual(['resume', 'watch_target', 'complete'])
        expect(await page.evaluate(() => window.sent.at(-1))).toMatchObject({
          item_id: 1,
          revision: 6,
        })
      } else {
        expect(await sent(page)).toEqual(['resume', 'watch_target'])
      }
    },
  )
}

test('offline saves queue transport failures but reject malformed success responses', async ({
  page,
  request,
}) => {
  await fixture(page, request, 'results?search_query=linux', { offline: true, queueId: 'test' })
  await page.evaluate(() => {
    window.GM_listValues = () => Object.keys(window.store)
    window.GM_xmlhttpRequest = ({ onload }) => onload({ status: 200, responseText: 'not JSON' })
  })
  const button = page.locator('.yt-recs-card')
  const queued = () =>
    page.evaluate(() => Object.keys(window.store).filter((k) => k.startsWith('pending:')))
  await button.click()
  expect(await queued()).toEqual([])
  await expect(button).toContainText('Retry')
  await page.evaluate(() => {
    window.GM_xmlhttpRequest = ({ onerror }) => onerror()
  })
  await button.click()
  await expect(button).toHaveText('Queued offline')
  expect(await queued()).toEqual(['pending:test:' + first])
})

for (const late of [false, true]) {
  test(
    'offline retry delay stays with its queue after a ' + (late ? 'late' : 'prior') + ' failure',
    async ({ page, request }) => {
      await page.addInitScript(() => {
        const interval = window.setInterval
        window.setInterval = (fn, time, ...args) => {
          if (time === 10000) {
            window.flush = fn
            return 0
          }
          return interval(fn, time, ...args)
        }
      })
      await fixture(page, request, 'results?search_query=linux', { offline: true, queueId: 'old' })
      const requests = await page.evaluate(
        async ({ first, second, replacement, late }) => {
          window.GM_listValues = () => Object.keys(window.store)
          window.GM_deleteValue = (k) => delete window.store[k]
          window.store['pending:old:' + first] = { video_id: first }
          const requests = []
          let reject
          window.GM_xmlhttpRequest = ({ data, onload }) => {
            const { video_id } = JSON.parse(data)
            requests.push(video_id)
            if (video_id === first) reject = () => onload({ status: 401 })
            else onload({ status: 200, responseText: '{"inserted":true}' })
          }
          const initial = window.flush()
          if (!late) {
            reject()
            await initial
            await window.flush()
          }
          window.store.browserKey = replacement
          window.store.pairingId = 'new'
          window.store['optIns:new'] = { offline: true, queueId: 'new' }
          window.store['pending:new:' + second] = { video_id: second }
          if (late) {
            reject()
            await initial
          }
          await window.flush()
          return requests
        },
        { first, second, replacement, late },
      )
      expect(requests).toEqual([first, second])
    },
  )
}

test('check the paired key and grant actions without changing the key', async ({
  page,
  request,
  context,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const issued = await request.post('/companion/keys', { headers, data: { name: 'Study browser' } })
  const { token } = await issued.json()
  const channel = 'UC' + 'c'.repeat(22)
  await fixture(
    page,
    request,
    'watch?v=' + first,
    { browserKey: token, status: true },
    async ({ headers, body, url }) => {
      const result = await request.post(url, {
        headers: { ...headers, Origin: 'https://www.youtube.com' },
        data: body,
      })
      return result.ok() ? await result.json() : { status: result.status() }
    },
  )
  await page.evaluate(
    ({ first, channel }) => {
      for (const [prop, content] of [
        ['videoId', first],
        ['channelId', channel],
      ]) {
        const meta = document.createElement('meta')
        meta.setAttribute('itemprop', prop)
        meta.content = content
        document.head.append(meta)
      }
    },
    { first, channel },
  )
  await click(page, 'Save to media-recs')
  await expect.poll(() => sent(page)).toEqual(['status', 'save'])
  await click(page, 'Rate ▴')
  const message = () =>
    page.evaluate(() => window.panelRoot.querySelector('[role=status]').textContent)
  await click(page, 'Check key')
  await expect.poll(message).toContain('Study browser · Save only')
  await click(page, 'Like')
  await expect.poll(message).toContain('Save and rate videos')
  await click(page, 'Block channel')
  await expect.poll(message).toContain('Block YouTube channels by ID')
  const app = await context.newPage()
  await app.goto('/')
  await app.locator('input[type=password]').fill('test-owner')
  await app.getByText('Open library').click()
  await app.getByText('Library tools', { exact: true }).click()
  const key = app.getByRole('region', { name: 'Study browser' })
  await key.getByText('Edit permissions').click()
  await key.getByLabel('Block YouTube channels by ID').check()
  await key.getByText('Quick ratings').click()
  await key.getByText('Save permissions').click()
  await expect(key).toContainText('block_channel')
  await page.bringToFront()
  await click(page, 'Block channel')
  await expect.poll(message).toContain('Channel blocked')
  expect(await page.evaluate(() => window.sent.at(-1).channel_id)).toBe(channel)
  await click(page, 'Like')
  await expect(page.locator('#yt-recs-companion')).toBeHidden()
  const library = await (await request.get('/library?query=' + first, { headers })).json()
  expect(library.items[0].rating).toBe('like')
  const rule = library.rules.find((r) => r.value === channel && r.kind === 'channel')
  expect((await request.delete('/rules/' + rule.id, { headers })).ok()).toBeTruthy()
})

test('channel blocking cancels if the video changes during confirmation', async ({
  page,
  request,
}) => {
  await fixture(page, request, 'watch?v=' + first)
  await page.evaluate((second) => {
    window.prompt = () => 'UC' + 'd'.repeat(22)
    window.confirm = () => {
      history.pushState({}, '', '/watch?v=' + second)
      return true
    }
  }, second)
  await click(page, 'Rate ▴')
  await click(page, 'Block channel')
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('[role=status]').textContent))
    .toContain('changed')
  expect(await sent(page)).toEqual([])
})

test('revoking status on a paired key reveals controls for a cached rated video', async ({
  page,
  request,
  context,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const issued = await request.post('/companion/keys', {
    headers,
    data: { name: 'Status browser', scopes: ['status'] },
  })
  const { token } = await issued.json()
  const ratedVideo = 'ytStatus001'
  const saved = await request.post('/items', {
    headers,
    data: { urls: ['https://youtu.be/' + ratedVideo], rating: 'like' },
  })
  expect(saved.ok()).toBeTruthy()
  const lookups = []
  await fixture(
    page,
    request,
    'watch?v=' + ratedVideo,
    { browserKey: token, status: true },
    async ({ headers, body, url }) => {
      const result = await request.post(url, { headers, data: body })
      const response = result.ok() ? await result.json() : { status: result.status() }
      if (body.action === 'status') lookups.push(response.rated ?? result.status())
      return response
    },
  )
  const host = page.locator('#yt-recs-companion')
  await expect.poll(() => lookups).toEqual([true])
  await expect(host).toBeHidden()
  const app = await context.newPage()
  await app.goto('/')
  await app.locator('input[type=password]').fill('test-owner')
  await app.getByText('Open library').click()
  await app.getByText('Library tools', { exact: true }).click()
  const key = app.getByRole('region', { name: 'Status browser' })
  await key.getByText('Edit permissions').click()
  await key.getByLabel('Check saved and rated status').uncheck()
  await key.getByText('Save permissions').click()
  await expect(key.getByText('Edit permissions')).toBeEnabled()
  await expect(key).toContainText('Save only')
  await page.bringToFront()
  await navigate(page, second)
  await expect(host).toBeVisible()
  await navigate(page, ratedVideo)
  await expect.poll(() => lookups).toEqual([true, 403, 403])
  await expect(host).toBeVisible()
  await click(page, 'Save to media-recs')
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('.bar button').textContent))
    .toBe('✓ Already saved')
  await click(page, 'Rate ▴')
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.textContent))
    .toContain('Enable “Check saved and rated status”')
  await click(page, 'Check key')
  await expect
    .poll(() => page.evaluate(() => window.panelRoot.querySelector('[role=status]').textContent))
    .toContain('Status browser · Save only')
  await click(page, 'Hide rated videos')
  await expect.poll(() => page.evaluate(() => window.store['optIns:initial'].status)).toBe(false)
  await expect(host).toBeVisible()
})

const feedCard = (id, inside = '', query = '') =>
  `<ytd-rich-item-renderer style="display:block;width:320px">${inside}
    <a id="thumbnail" href="/watch?v=${id}${query}" style="display:block;height:60px"></a>
    <h3><a href="/watch?v=${id}${query}">Talk ${id}</a></h3></ytd-rich-item-renderer>`

for (const [name, route] of [
  ['home', ''],
  ['subscriptions', 'feed/subscriptions'],
]) {
  test(`the ${name} feed gets buttons for videos only and follows recycled cards`, async ({
    page,
    request,
  }) => {
    await fixture(page, request, route, {}, () => ({ inserted: true }))
    const html =
      feedCard(second) +
      feedCard('ytAdvert001', '<ytd-ad-slot-renderer></ytd-ad-slot-renderer>') +
      feedCard('ytMixture01', '', '&list=RDytMixture01&start_radio=1') +
      feedCard(
        'ytPlaylst01',
        '<yt-collection-thumbnail-view-model></yt-collection-thumbnail-view-model>',
      ) +
      feedCard('ytPosting01', '<ytd-post-renderer></ytd-post-renderer>') +
      '<ytd-rich-item-renderer><a href="/@lab">A channel</a></ytd-rich-item-renderer>'
    await page.evaluate((html) => {
      document.querySelector('ytd-video-renderer').outerHTML = `<div id="feed">${html}</div>`
    }, html)
    const buttons = page.locator('.yt-recs-card')
    await expect(buttons).toHaveCount(1)
    await expect(buttons).toHaveAttribute('data-id', second)
    await page.locator('#thumbnail').first().hover()
    await buttons.click()
    await expect(buttons).toHaveAccessibleName('✓ Saved to media-recs')
    // YouTube reuses the card for another video, then for an advert.
    await page.evaluate((id) => {
      for (const link of document.querySelectorAll('#feed > :first-child a'))
        link.href = '/watch?v=' + id
    }, first)
    await expect(buttons).toHaveAttribute('data-id', first)
    await expect(buttons).toHaveAccessibleName('Save to media-recs')
    await page.evaluate(() =>
      document
        .querySelector('#feed > :first-child')
        .prepend(document.createElement('ytd-ad-slot-renderer')),
    )
    await expect(buttons).toHaveCount(0)
    expect(await page.evaluate(() => window.sent.map((item) => item.video_id))).toEqual([second])
  })
}

test('a long feed checks changed cards only and catches up after a video', async ({
  page,
  request,
}) => {
  await fixture(page, request, '')
  const ids = Array.from({ length: 600 }, (_, n) => 'ytFeed' + String(n).padStart(5, '0'))
  await page.evaluate(
    (html) => {
      document.querySelector('ytd-video-renderer').outerHTML = `<div id="feed">${html}</div>`
    },
    ids.map((id) => feedCard(id)).join(''),
  )
  const buttons = page.locator('.yt-recs-card')
  await expect(buttons).toHaveCount(600)
  // Placing the buttons changes the page too. Wait for that last small scan.
  await page.waitForTimeout(1200)
  await page.evaluate(() => {
    window.checked = new Set()
    const find = Element.prototype.querySelector
    Element.prototype.querySelector = function (selector) {
      if (this.matches('ytd-rich-item-renderer')) window.checked.add(this)
      return find.call(this, selector)
    }
  })
  await page.evaluate(
    (html) => document.querySelector('#feed').insertAdjacentHTML('beforeend', html),
    feedCard(second),
  )
  await expect(buttons).toHaveCount(601)
  await page.waitForTimeout(1200)
  expect(await page.evaluate(() => window.checked.size)).toBe(1)
  // The feed changes while a video is open. The script skips it there and catches up on return.
  await navigate(page, first)
  await page.evaluate(() => {
    for (const link of document.querySelectorAll('#feed > :first-child a'))
      link.href = '/watch?v=ytChanged01'
  })
  await page.waitForTimeout(700)
  await expect(buttons.first()).toHaveAttribute('data-id', ids[0])
  await page.evaluate(() => {
    history.pushState({}, '', '/')
    window.dispatchEvent(new Event('yt-navigate-finish'))
    document.querySelector('#feed > :last-child').remove()
  })
  await expect(buttons.first()).toHaveAttribute('data-id', 'ytChanged01')
})
