import { Buffer } from 'node:buffer'
import { test, expect } from '@playwright/test'
import { openActions } from './cards'
import AxeBuilder from '@axe-core/playwright'

test.use({ reducedMotion: 'reduce' })

const headers = { Authorization: 'Bearer test-owner' }
const inserted = []
test.afterEach(async ({ request }) => {
  const ids = inserted.splice(0)
  if (ids.length) await request.post('/bulk', { headers, data: { action: 'delete', ids } })
})
async function add(request, data) {
  const response = await request.post('/items', { headers, data })
  expect(response.ok()).toBe(true)
  const rows = await response.json()
  inserted.push(...rows.map((row) => row.id))
  return rows.map((row) => row.id)
}
async function login(page, path = '') {
  await page.goto('/#/' + path)
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library' }).click()
  await expect(page.getByRole('banner')).toBeVisible()
}
const links = (name, count) =>
  Array.from({ length: count }, (_, i) => 'https://example.org/' + name + '/' + i)

async function contrast(locator) {
  return locator.evaluate((element) => {
    const luminance = (color) => {
      const [r, g, b] = color
        .match(/[\d.]+/g)
        .slice(0, 3)
        .map((v) => v / 255)
        .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
      return 0.2126 * r + 0.7152 * g + 0.0722 * b
    }
    const style = getComputedStyle(element)
    const pair = [luminance(style.color), luminance(style.backgroundColor)].sort((a, b) => b - a)
    return (pair[0] + 0.05) / (pair[1] + 0.05)
  })
}

test('undo notices stay readable at rest, on hover and with keyboard focus', async ({
  page,
  request,
}) => {
  await add(request, { urls: links('readable-undo', 2) })
  await add(request, { urls: [], title: 'Readable undo book', media_type: 'book' })
  await login(page)
  const search = page.getByRole('searchbox')
  await search.fill('readable-undo')
  await expect(page.locator('article')).toHaveCount(2)
  page.once('dialog', (d) => d.accept())
  await openActions(page.locator('article').first())
  await page.locator('article').first().getByRole('button', { name: 'Move to recycle' }).click()
  const undo = page.getByRole('button', { name: 'Undo move to recycle bin' })
  await expect(undo).toBeVisible()
  expect(await contrast(undo)).toBeGreaterThan(4.5)
  await undo.hover()
  expect(await contrast(undo)).toBeGreaterThan(4.5)
  await undo.focus()
  expect(await contrast(undo)).toBeGreaterThan(4.5)
  const { violations } = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa', 'best-practice'])
    .analyze()
  expect(violations.map((v) => [v.id, v.nodes.map((n) => n.target)])).toEqual([])

  await search.fill('Readable undo book')
  await expect(page.locator('article')).toHaveCount(1)
  await page.locator('article a.title').click()
  await page.getByRole('button', { name: 'Record progress' }).click()
  await page.getByLabel('Current page').fill('12')
  await page.getByRole('button', { name: 'Save progress' }).click()
  const progress = page.locator('.notice').getByRole('button', { name: /^Undo .*progress/i })
  await expect(progress).toBeVisible()
  expect(await contrast(progress)).toBeGreaterThan(4.5)
})

test('unsaved comments and links ask before closing', async ({ page, request }) => {
  await add(request, { urls: links('discard', 1) })
  await login(page)
  await page.getByRole('searchbox').fill('/discard/')
  await expect(page.locator('article')).toHaveCount(1)
  const dialog = page.getByRole('dialog')
  const prompts = []
  let accept = false
  page.on('dialog', (d) => {
    prompts.push(d.message())
    return accept ? d.accept() : d.dismiss()
  })
  const cases = [
    [page.getByRole('button', { name: 'Add comment' }), dialog.getByLabel('What should')],
    [
      page.locator('header').getByRole('button', { name: 'Add media' }),
      dialog.getByPlaceholder('https://…'),
    ],
  ]
  for (const [open, field] of cases) {
    // An unchanged dialog closes at once, also after edits that were taken back.
    await open.click()
    await field.fill('draft')
    await field.fill('')
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    expect(prompts).toHaveLength(0)

    await open.click()
    await field.fill('https://example.org/a\nhttps://example.org/b')
    for (const close of [
      () => page.keyboard.press('Escape'),
      () => page.keyboard.press('Escape'),
      () => dialog.getByRole('button', { name: 'Cancel' }).click(),
      () => dialog.getByRole('button', { name: 'Close dialog' }).click(),
    ]) {
      await close()
      await expect(dialog).toBeVisible()
      await expect(field).toHaveValue('https://example.org/a\nhttps://example.org/b')
    }
    expect(prompts).toHaveLength(4)
    accept = true
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    accept = false
    prompts.length = 0
  }
  await cases[0][0].click()
  await cases[0][1].fill('Kept')
  await dialog.getByRole('button', { name: 'Save comment' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page.locator('article')).toContainText('Kept')
  await openActions(page.locator('article'))
  await page.locator('article').getByRole('button', { name: 'Edit details' }).click()
  await expect(dialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  expect(prompts).toHaveLength(0)
})

test('keyboard focus survives saves and moves on when a card leaves the view', async ({
  page,
  request,
}) => {
  await add(request, { urls: links('keep-focus', 5) })
  await login(page)
  await page.getByRole('searchbox').fill('/keep-focus/')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(5)
  const card = cards.nth(3)
  for (const name of ['Neutral', 'Favorite', 'In progress']) {
    const control = card.getByRole('button', { name, exact: true })
    await control.focus()
    await page.keyboard.press('Enter')
    await expect(control).toHaveAttribute('aria-pressed', 'true')
    await expect(control).toBeFocused()
  }
  await card.getByRole('button', { name: 'Save for later' }).focus()
  await page.keyboard.press('Enter')
  await expect(card.getByRole('button', { name: 'Remove from saved queue' })).toBeFocused()

  await card.getByRole('button', { name: 'Add comment' }).focus()
  await page.keyboard.press('Enter')
  await page.getByLabel('What should').fill('Noted')
  await page.getByRole('button', { name: 'Save comment' }).click()
  await expect(card.getByRole('button', { name: 'Edit comment' })).toBeFocused()

  await page.getByRole('button', { name: 'Unrated', exact: false }).first().click()
  await expect(cards).toHaveCount(4)
  await cards.nth(1).getByRole('button', { name: 'Dislike', exact: true }).focus()
  const next = await cards.nth(2).getAttribute('data-item')
  await page.keyboard.press('Enter')
  await expect(cards).toHaveCount(3)
  await expect(page.locator('article[data-item="' + next + '"] a.title')).toBeFocused()

  await cards.first().locator('a.title').click()
  const like = page.getByRole('button', { name: 'Like', exact: true })
  await like.focus()
  await page.keyboard.press('Enter')
  await expect(like).toHaveAttribute('aria-pressed', 'true')
  await expect(like).toBeFocused()
})

test('new items hidden by the current filters are reported and reachable', async ({
  page,
  request,
}) => {
  await login(page, 'media/book')
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  const read = page
    .locator('.panel')
    .getByRole('group', { name: 'Status', exact: true })
    .getByRole('button', { name: 'Read', exact: true })
  await read.click()
  const dialog = page.getByRole('dialog')
  const open = page.locator('header').getByRole('button', { name: 'Add media' })
  const notice = page.locator('.notice').filter({ hasText: 'hidden by the current view' })
  const track = async (query) => {
    const { items } = await (await request.get('/page', { headers, params: { query } })).json()
    inserted.push(...items.map((item) => item.id))
  }
  await open.click()
  await dialog.getByLabel('Title or topic').fill('Hidden arrival')
  await dialog.getByRole('button', { name: 'Save work' }).click()
  await expect(notice).toBeVisible()
  await track('Hidden arrival')
  await expect(read).toHaveAttribute('aria-pressed', 'true')
  await notice.getByRole('button', { name: 'Open item' }).click()
  await expect(page.getByRole('heading', { name: 'Hidden arrival' })).toBeVisible()
  await expect(notice).toHaveCount(0)
  await page.getByRole('button', { name: 'Back to library' }).click()

  await open.click()
  await dialog.getByPlaceholder('https://…').fill(links('hidden-batch', 2).join('\n'))
  await dialog.getByRole('button', { name: 'Preview links' }).click()
  await dialog.getByRole('button', { name: 'Import selected (2)' }).click()
  await expect(notice).toContainText('2 new items')
  await track('/hidden-batch/')
  await notice.getByRole('button', { name: 'Clear filters' }).click()
  await expect(page.locator('article').filter({ hasText: '/hidden-batch/' })).toHaveCount(2)
  await expect(notice).toHaveCount(0)

  await open.click()
  await dialog.getByPlaceholder('https://…').fill('https://example.org/visible-arrival')
  await dialog.getByRole('button', { name: 'Save links' }).click()
  await expect(page.locator('article').filter({ hasText: 'visible-arrival' })).toBeVisible()
  await track('visible-arrival')
  await expect(notice).toHaveCount(0)

  // Changing the view by hand also ends the notice.
  const search = page.getByRole('searchbox')
  await search.fill('nothing matches this')
  await expect(page.getByText('No matching items')).toBeVisible()
  await open.click()
  await dialog.getByPlaceholder('https://…').fill('https://example.org/late-arrival')
  await dialog.getByRole('button', { name: 'Save links' }).click()
  await expect(notice).toBeVisible()
  await track('late-arrival')
  await search.fill('late-arrival')
  await expect(page.locator('article')).toHaveCount(1)
  await expect(notice).toHaveCount(0)
})

test('a file import keeps the group and search and reports hidden items', async ({
  page,
  request,
}) => {
  const group = await (
    await request.post('/groups', { headers, data: { name: 'Import scope' } })
  ).json()
  await login(page)
  await page.getByRole('button', { name: 'Import scope', exact: true }).click()
  await page.getByRole('searchbox').fill('scoped search')
  await page.getByRole('button', { name: 'Library tools' }).click()
  await page.locator('input[type=file]').setInputFiles({
    name: 'rows.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('title,url\nImported row,https://example.org/imported-row\n'),
  })
  await page.getByRole('button', { name: 'Review file' }).click()
  await page.getByRole('button', { name: 'Import selected (1)' }).click()
  await expect(
    page.locator('.notice').filter({ hasText: 'hidden by the current view' }),
  ).toBeVisible()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('All media / Import scope')
  await expect(page.getByRole('searchbox')).toHaveValue('scoped search')
  const { items } = await (
    await request.get('/page', { headers, params: { query: 'imported-row' } })
  ).json()
  inserted.push(...items.map((item) => item.id))
  await request.delete('/groups/' + group.id, { headers })
})

test('background changes leave a scrolled item page where it is', async ({ page, request }) => {
  const [id] = await add(request, { urls: [], title: 'Scrolled page', media_type: 'book' })
  await page.setViewportSize({ width: 1000, height: 420 })
  await login(page, 'item/' + id)
  await request.put('/items/' + id + '/comment', {
    headers,
    data: { user_comment: 'A long note.\n'.repeat(60), feedback: [] },
  })
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByText('A long note.')).toBeVisible()
  const like = page.getByRole('button', { name: 'Like', exact: true })
  await like.click()
  await expect(like).toHaveAttribute('aria-pressed', 'true')
  await expect(like).toBeFocused()
  await page.evaluate(() => window.scrollTo(0, 600))
  const reloaded = page.waitForResponse((r) => r.url().endsWith('/items/' + id))
  await request.put('/items/' + id + '/comment', {
    headers,
    data: { user_comment: 'A new note.\n'.repeat(60), feedback: [] },
  })
  await page.evaluate(() => new BroadcastChannel('media-recs').postMessage('changed'))
  await reloaded
  await expect(page.getByText('A new note.')).toBeVisible()
  await expect(like).toBeFocused()
  expect(await page.evaluate(() => window.scrollY)).toBe(600)

  // Also when the focused button is cut off or behind the sticky header.
  const top = await like.evaluate((e) => e.getBoundingClientRect().top + window.scrollY)
  for (const [n, offset] of [-30, 10, 40, 75].entries()) {
    const scrolled = await page.evaluate((y) => {
      window.scrollTo(0, y)
      return window.scrollY
    }, top - offset)
    const note = 'Background note ' + n + '.'
    await request.put('/items/' + id + '/comment', {
      headers,
      data: { user_comment: (note + '\n').repeat(60), feedback: [] },
    })
    await page.evaluate(() => new BroadcastChannel('media-recs').postMessage('changed'))
    await expect(page.getByText(note)).toBeVisible()
    await expect(like).toBeFocused()
    expect(await page.evaluate(() => window.scrollY)).toBe(scrolled)
  }
  // The owner's own change does not move the page either while the button stays in place.
  const scrolled = await page.evaluate(() => window.scrollY)
  await page.keyboard.press('Enter')
  await expect(like).toHaveAttribute('aria-pressed', 'false')
  await expect(like).toBeFocused()
  expect(await page.evaluate(() => window.scrollY)).toBe(scrolled)
})

test('closing the editor with Escape keeps the bulk selection', async ({ page, request }) => {
  await add(request, { urls: links('escape-selection', 3) })
  await login(page)
  await page.getByRole('searchbox').fill('/escape-selection/')
  const boxes = page.locator('article input[type=checkbox]')
  await expect(boxes).toHaveCount(3)
  for (const box of await boxes.all()) await box.check()
  const dialog = page.getByRole('dialog')
  for (const focus of [
    () => dialog.getByRole('heading', { name: 'Add media' }).click(),
    () => dialog.getByRole('button', { name: 'Cancel' }).focus(),
    () => dialog.getByPlaceholder('https://…').focus(),
  ]) {
    await page.locator('header').getByRole('button', { name: 'Add media' }).click()
    await expect(dialog).toBeVisible()
    await focus()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(page.locator('article input:checked')).toHaveCount(3)
  }
  await page.locator('article').first().getByRole('button', { name: 'Neutral' }).focus()
  await page.keyboard.press('Escape')
  await expect(page.locator('article input:checked')).toHaveCount(0)
})

test('a card moved with the keyboard stays in view, but a scrolled page stays put', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  const ids = await add(request, { urls: links('move-focus', 10) })
  for (const id of ids) {
    const queued = await request.post('/later/' + id, { headers, data: { action: 'add' } })
    expect(queued.ok()).toBe(true)
  }
  await login(page)
  await page.getByRole('navigation', { name: 'Continue' }).getByText('Save for later').click()
  await page.getByRole('searchbox').fill('/move-focus/')
  await page.getByRole('button', { name: 'List view' }).click()
  const cards = page.locator('article')
  await expect(cards).toHaveCount(10)
  const press = async (id, name, place) => {
    await page.keyboard.press('Enter')
    await expect(cards.nth(place)).toHaveAttribute('data-item', id)
    const control = page
      .locator('article[data-item="' + id + '"]')
      .getByRole('button', { name, exact: true })
    await expect(control).toBeFocused()
    // Browsers round scroll positions, so allow a fraction of a pixel.
    await expect(control).toBeInViewport({ ratio: 0.95 })
  }
  const first = await cards.first().getAttribute('data-item')
  await cards.first().getByRole('button', { name: 'Down', exact: true }).focus()
  for (const place of [1, 2, 3, 4]) await press(first, 'Down', place)
  const last = await cards.last().getAttribute('data-item')
  await cards.last().getByRole('button', { name: 'Up', exact: true }).focus()
  for (const place of [8, 7, 6]) await press(last, 'Up', place)

  // A control that was already off screen does not pull the page back.
  await page.evaluate(() => window.scrollTo(0, 0))
  await expect(page.locator(':focus')).not.toBeInViewport()
  await page.keyboard.press('Enter')
  await expect(cards.nth(5)).toHaveAttribute('data-item', last)
  await expect(cards.nth(5).getByRole('button', { name: 'Up', exact: true })).toBeFocused()
  expect(await page.evaluate(() => window.scrollY)).toBe(0)
})

test('a failed save returns focus and repeated Escape keeps the draft', async ({
  page,
  request,
}) => {
  await add(request, { urls: links('failed-save', 1) })
  await login(page)
  await page.getByRole('searchbox').fill('/failed-save/')
  await page.getByRole('button', { name: 'Add comment' }).click()
  const dialog = page.getByRole('dialog')
  const field = dialog.getByLabel('What should')
  let prompts = 0
  page.on('dialog', (d) => {
    prompts++
    return d.dismiss()
  })
  await page.route('**/items/*/comment', (route) =>
    route.fulfill({ status: 409, json: { detail: 'This item changed.' } }),
  )
  await field.fill('Keep this draft')
  const save = dialog.getByRole('button', { name: 'Save comment' })
  await save.click()
  await expect(dialog.getByRole('alert')).toContainText('This item changed.')
  await expect(save).toBeFocused()
  // Focus can also leave the dialog, for example after a click on the page behind it.
  await page.evaluate(() => document.activeElement.blur())
  for (let n = 1; n <= 5; n++) {
    await page.keyboard.press('Escape')
    await expect.poll(() => prompts).toBe(n)
    await expect(dialog).toBeVisible()
    await expect(field).toHaveValue('Keep this draft')
  }
})

test('an unfinished duration range is explained beside the fields', async ({ page }) => {
  await login(page)
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  const rejected = []
  page.on('response', (r) => r.status() >= 400 && rejected.push(r.url()))
  const min = page.getByLabel('Min minutes')
  const max = page.getByLabel('Max minutes')
  await min.fill('20')
  await max.press('6')
  await expect(page.locator('#range-error')).toHaveText('Min minutes cannot exceed Max minutes.')
  await expect(max).toHaveAttribute('aria-invalid', 'true')
  await page.waitForTimeout(400)
  await max.press('0')
  await expect(max).toHaveValue('60')
  await expect(page.locator('#range-error')).toHaveCount(0)
  await min.fill('9999')
  await expect(page.locator('#range-error')).toContainText('1 to 1440')
  await page.waitForTimeout(400)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(rejected).toEqual([])
  await page.getByRole('button', { name: 'Reset filters' }).click()
  await expect(min).toHaveValue('')
  await expect(page.locator('#range-error')).toHaveCount(0)
})

test('the narrow header keeps its search box with wide fonts', async ({ page }) => {
  await login(page)
  for (const spacing of ['normal', '0.09em']) {
    await page.addStyleTag({ content: '* { letter-spacing: ' + spacing + ' !important }' })
    for (const width of [320, 390, 640]) {
      await page.setViewportSize({ width, height: 800 })
      const header = await page.locator('header').boundingBox()
      const search = await page.locator('.search').boundingBox()
      const heading = await page.getByRole('heading', { level: 1 }).boundingBox()
      const top = await page.evaluate(() =>
        parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--top')),
      )
      expect(header.height, width + ' ' + spacing).toBe(top)
      expect(search.y + search.height).toBeLessThan(header.y + header.height)
      expect(heading.y).toBeGreaterThanOrEqual(header.y + header.height)
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      )
    }
  }
})

test('recycling from an item page returns to the list, and a failure stays', async ({
  page,
  request,
}) => {
  const ids = await add(request, { urls: links('recycle-detail', 12) })
  await login(page)
  await page.getByRole('searchbox').fill('/recycle-detail/')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(12)
  const target = page.locator('article[data-item="' + ids[3] + '"]')
  await target.locator('a.title').focus()
  const position = await page.evaluate(() => window.scrollY)
  await page.keyboard.press('Enter')
  const recycle = page.getByRole('button', { name: 'Move to recycle bin' })
  await expect(recycle).toBeVisible()
  page.on('dialog', (d) => d.accept())
  await page.route('**/bulk', (route) =>
    route.fulfill({ status: 409, json: { detail: 'This item changed.' } }),
  )
  await recycle.click()
  await expect(page.getByRole('alert')).toHaveText('This item changed.')
  await expect(page).toHaveURL(/#\/item\//)
  await page.unroute('**/bulk')
  await recycle.click()
  await expect(page).toHaveURL(/#\/media\/all$/)
  await expect(cards).toHaveCount(11)
  await expect(page.getByRole('searchbox')).toHaveValue('/recycle-detail/')
  expect(position).toBeGreaterThan(0)
  await expect
    .poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - position))
    .toBeLessThan(400)
  await page.getByRole('button', { name: 'Undo move to recycle bin' }).click()
  await expect(cards).toHaveCount(12)
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('rating and status changes name the item and offer one Undo', async ({ page, request }) => {
  await add(request, { urls: [], title: 'Undo first pick', media_type: 'book' })
  await add(request, { urls: [], title: 'Undo second pick', media_type: 'book' })
  await login(page)
  await page.getByRole('button', { name: /^Unrated/ }).click()
  await page.getByRole('searchbox').fill('undo pick')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(2)
  await cards
    .filter({ hasText: 'Undo first pick' })
    .getByRole('button', { name: 'Dislike' })
    .click()
  await expect(cards).toHaveCount(1)
  await expect(page.locator('.notice')).toContainText('“Undo first pick” rated Dislike')
  await cards.getByRole('button', { name: 'Dismissed' }).click()
  // A dismissed item also leaves Unrated, and the newer notice replaces the first one.
  await expect(cards).toHaveCount(0)
  await expect(page.locator('.notice')).toHaveCount(1)
  await expect(page.locator('.notice')).toContainText('“Undo second pick” marked Dismissed')
  await page.getByRole('button', { name: /^Undo “Undo second pick”/ }).click()
  await expect(cards).toHaveCount(1)
  await expect(cards).toContainText('Undo second pick')
  await expect(page.locator('.notice')).toHaveText('Change restored')
})

test('adding a title that is already saved asks first', async ({ page, request }) => {
  const [saved] = await add(request, {
    urls: [],
    title: 'Twice Saved Film',
    media_type: 'film',
    creator: 'A. Director',
  })
  await login(page)
  const dialog = page.getByRole('dialog')
  async function fill() {
    await page.getByRole('button', { name: 'Add media' }).click()
    await dialog.getByPlaceholder('https://…').fill('https://example.org/twice-saved')
    await dialog.getByLabel('Title or topic').fill('twice saved film')
    await dialog.getByText('Media type ·').click()
    await dialog.getByRole('button', { name: 'Film', exact: true }).click()
    await dialog.getByRole('button', { name: 'Save links' }).click()
  }
  await fill()
  const warning = dialog.getByRole('alert')
  await expect(warning).toContainText('Twice Saved Film · Film · A. Director')
  const button = await dialog.getByRole('button', { name: 'Save links' }).boundingBox()
  const box = await warning.boundingBox()
  // The choices are neutral. Only the warning itself has the alert color.
  const color = (element) => element.evaluate((e) => getComputedStyle(e).color)
  const normal = await color(page.locator('html'))
  expect(await color(warning)).not.toBe(normal)
  for (const name of ['Open saved item', 'Save separate item'])
    expect(await color(warning.getByRole('button', { name }))).toBe(normal)
  expect(await color(warning.locator('li span'))).toBe(normal)
  expect(box.y).toBeGreaterThan(0)
  expect(box.y + box.height).toBeLessThanOrEqual(button.y)
  const { violations } = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa', 'best-practice'])
    .analyze()
  expect(violations.map((v) => [v.id, v.nodes.map((n) => n.target)])).toEqual([])
  // Editing the title drops the earlier answer.
  await dialog.getByLabel('Title or topic').fill('Twice saved  FILM')
  await expect(warning).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Save links' }).click()
  await expect(warning).toBeVisible()
  const response = page.waitForResponse((r) => r.url().endsWith('/items') && r.status() === 200)
  await dialog.getByRole('button', { name: 'Save separate item' }).click()
  const [row] = await (await response).json()
  inserted.push(row.id)
  expect(row.inserted).toBe(true)
  await expect(dialog).toHaveCount(0)

  await request.post('/bulk', { headers, data: { action: 'delete', ids: [row.id] } })
  await fill()
  page.once('dialog', (d) => d.accept())
  await dialog.getByRole('button', { name: 'Open saved item' }).click()
  await expect(page).toHaveURL(new RegExp('#/item/' + saved + '$'))
  await expect(page.getByRole('heading', { name: 'Twice Saved Film' })).toBeVisible()
})

test('a double click or a second Enter does not accept the duplicate warning', async ({
  page,
  request,
}) => {
  await add(request, {
    urls: [],
    title: 'Double Click Film',
    media_type: 'film',
    creator: 'A. Director',
  })
  await login(page)
  const dialog = page.getByRole('dialog')
  const warning = dialog.getByRole('alert')
  const title = dialog.getByLabel('Title or topic')
  let answers = 0
  let discards = 0
  page.on('response', (r) => {
    if (r.request().method() === 'POST' && r.url().endsWith('/items')) answers++
  })
  page.on('dialog', (d) => {
    // The second click may reach "Open saved item", which asks before it leaves.
    if (d.message().startsWith('Discard this new item')) discards++
    return d.accept()
  })
  for (const [width, height] of [
    [1280, 720],
    [1280, 1500],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height })
    for (const pause of [0, 60, 200, 400, 'Enter']) {
      await page.getByRole('button', { name: 'Add media' }).click()
      await title.fill('double click film')
      await dialog.getByText('Media type ·').click()
      await dialog.getByRole('button', { name: 'Film', exact: true }).click()
      answers = 0
      if (pause === 'Enter') {
        await title.press('Enter')
        await expect(warning).toBeVisible()
        // The warning appears before the save ends, and Enter does nothing until then.
        // Firefox keeps the focus in the disabled field meanwhile.
        await expect(title).toBeEnabled()
        await expect(title).toBeFocused()
        await page.keyboard.press('Enter')
        await expect.poll(() => answers).toBe(2)
      } else {
        const save = dialog.getByRole('button', { name: 'Save work' })
        await save.scrollIntoViewIfNeeded()
        const { x, y, width: w, height: h } = await save.boundingBox()
        await page.mouse.click(x + w / 2, y + h / 2)
        await page.waitForTimeout(pause)
        await page.mouse.click(x + w / 2, y + h / 2)
        await expect.poll(() => answers).toBeGreaterThan(0)
      }
      await expect(warning).toContainText('Double Click Film')
      await expect(dialog.getByRole('button', { name: 'Save separate item' })).toBeInViewport()
      const { items } = await (
        await request.get('/library?query=double+click+film', { headers })
      ).json()
      expect(items).toHaveLength(1)
      await dialog.getByRole('button', { name: 'Cancel' }).click()
      await expect(dialog).toHaveCount(0)
    }
  }
  expect(discards).toBe(0)
})
