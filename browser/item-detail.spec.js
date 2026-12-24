import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

const headers = { Authorization: 'Bearer test-owner' }
// Browser cases share one server per engine. Remove only this test's inserts
// so subsequent rating totals do not include these fixtures.
const inserted = []
test.afterEach(async ({ request }) => {
  if (!inserted.length) return
  const response = await request.post('/bulk', {
    headers,
    data: { action: 'delete', ids: inserted.splice(0) },
  })
  expect(response.ok()).toBe(true)
})
async function add(request, data) {
  const response = await request.post('/items', { headers, data })
  expect(response.ok()).toBe(true)
  const rows = await response.json()
  inserted.push(...rows.filter((row) => row.inserted).map((row) => row.id))
  return rows[0].id
}
async function login(page, path) {
  await page.goto('/#/' + path)
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library' }).click()
}

test('a title-only bookmark opens after login, updates, and recovers from recycling', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 360, height: 760 })
  const title = 'Bookmarked work'
  const id = await add(request, { urls: [], media_type: 'book', title, creator: 'J North' })
  await login(page, 'item/' + id)
  const heading = page.getByRole('heading', { name: title })
  await expect(heading).toBeVisible()
  await expect(page.getByText('Open source')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Back to library' })).toBeFocused()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  const { violations } = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'best-practice'])
    .analyze()
  expect(violations.map((v) => [v.id, v.nodes.map((n) => n.target)])).toEqual([])
  const read = page.getByRole('button', { name: 'Read', exact: true })
  await read.press('Enter')
  await expect(read).toHaveAttribute('aria-pressed', 'true')
  await page.reload()
  await expect(read).toHaveAttribute('aria-pressed', 'true')
  page.once('dialog', (d) => d.accept())
  await page.getByRole('button', { name: 'Move to recycle bin' }).click()
  await expect(page).toHaveURL(/#\/media\/all$/)
  await page.getByRole('button', { name: 'Undo move to recycle bin' }).click()
  await expect(page.locator('article').filter({ hasText: title })).toBeVisible()
  await expect(page.getByRole('searchbox')).toBeVisible()
})

test('history restores the list and selection stays cleared, private searches require opt-in', async ({
  page,
  request,
}) => {
  const prefix = 'route-private'
  const urls = Array.from({ length: 18 }, (_, i) => 'https://example.org/' + prefix + '/' + i)
  await add(request, { urls, rating: 'like' })
  await login(page, 'media/web')
  const search = page.getByRole('searchbox')
  await search.fill(prefix)
  await page.getByLabel('List view').click()
  await page.getByLabel('Sort').selectOption('Oldest')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(18)
  const card = cards.nth(9)
  await card.getByRole('checkbox').check()
  const title = card.locator('a.title')
  await title.focus()
  const y = await page.evaluate(() => window.scrollY)
  expect(y).toBeGreaterThan(0)
  await title.press('Enter')
  await expect(page).toHaveURL(/#\/item\/\d+$/)
  await expect(page.getByRole('heading', { name: urls[9] })).toBeVisible()
  const source = page.getByRole('link', { name: 'Open source' })
  await expect(source).toHaveAttribute('href', urls[9])
  await expect(source).toHaveAttribute('target', '_blank')
  await page.goBack()
  await expect(title).toBeFocused()
  await expect(card.getByRole('checkbox')).not.toBeChecked()
  await expect(search).toHaveValue(prefix)
  await expect
    .poll(async () => Math.abs((await page.evaluate(() => window.scrollY)) - y))
    .toBeLessThan(4)
  await page.goForward()
  await expect(source).toBeVisible()
  await page.reload()
  await expect(source).toBeVisible()
  expect(page.url()).not.toContain(prefix)
  expect(await page.evaluate(() => JSON.stringify(history.state))).not.toContain(prefix)
  await page.getByText('Back to library').click()
  await expect(search).toHaveValue('')
  await expect(page).toHaveURL(/#\/media\/web$/)
  await expect(page.getByLabel('List view')).toHaveAttribute('aria-pressed', 'true')
  await page.locator('button.filters').click()
  await page.getByLabel('Remember search').check()
  await page.getByLabel('Close panel').click()
  await search.fill(prefix)
  await expect(cards).toHaveCount(18)
  await title.click()
  await expect(source).toHaveAttribute('href', urls[9])
  await page.reload()
  await expect(source).toBeVisible()
  await page.getByText('Back to library').click()
  await expect(search).toHaveValue(prefix)
  await expect(cards).toHaveCount(18)
  await expect(card.locator('.source')).toHaveAttribute('href', urls[9])
})

test('reload restores an accepted page without restoring a bulk selection', async ({
  page,
  request,
}) => {
  const urls = Array.from({ length: 12 }, (_, i) => 'https://example.org/paging-detail/' + i)
  await add(request, { urls, rating: 'neutral' })
  await login(page, 'media/web')
  await page.getByRole('navigation', { name: 'Library', exact: true }).getByText('Neutral').click()
  await page.getByLabel('View options').click()
  await page.getByRole('group', { name: 'Browsing' }).getByText('Pages', { exact: true }).click()
  await page.getByRole('group', { name: 'Page size' }).getByText('10', { exact: true }).click()
  const next = page.getByRole('button', { name: 'Next', exact: true })
  await next.click()
  const position = page.getByText(/^2 \/ \d+ · \d+ results/)
  await expect(position).toBeVisible()
  const first = page.locator('article').first()
  const href = await first.locator('.title').getAttribute('href')
  await first.getByRole('checkbox').check()
  // Reload again while the first restore is waiting for its library response.
  const started = Promise.withResolvers()
  const release = Promise.withResolvers()
  await page.route(
    '**/library?*',
    async (route) => {
      started.resolve()
      await release.promise
      await route.abort()
    },
    { times: 1 },
  )
  try {
    await page.reload()
    await started.promise
    await page.reload()
  } finally {
    release.resolve()
  }
  await expect(position).toBeVisible()
  expect(await page.evaluate(() => sessionStorage.getItem('media-recs-browse'))).toBeNull()
  await expect(first.locator('.title')).toHaveAttribute('href', href)
  await expect(first.getByRole('checkbox')).not.toBeChecked()
  await expect(
    page
      .getByRole('navigation', { name: 'Library', exact: true })
      .getByRole('button', { name: /Neutral/ }),
  ).toHaveAttribute('aria-pressed', 'true')
})

test('Continue follows the queue across media, detail and empty views', async ({
  page,
  request,
}) => {
  const book = await add(request, { urls: [], media_type: 'book', title: 'Resume65 routing guide' })
  const show = await add(request, {
    urls: [],
    media_type: 'tv_show',
    title: 'Resume65 series',
    screen: {
      provider: 'TVmaze',
      source_id: '392122',
      title: 'Resume65 series',
      runtime_minutes: 42,
      watched_episodes: [[1, 1]],
    },
  })
  const older = await add(request, { urls: [], media_type: 'book', title: 'Resume65 older book' })
  const progress = await request.post('/bulk', {
    headers,
    data: { ids: [book], action: 'status', value: 'in_progress' },
  })
  expect(progress.ok()).toBe(true)
  const queued = await request.post('/later/' + show, { headers, data: { action: 'add' } })
  expect(queued.ok()).toBe(true)
  await login(page, 'media/all')
  await page.getByRole('button', { name: 'Continue', exact: true }).click()
  await page.getByRole('searchbox').fill('Resume65 ')
  const cards = page.locator('article')
  await expect(cards.locator('a.title')).toHaveText(['Resume65 series', 'Resume65 routing guide'])
  await expect(cards.first()).toContainText('42:00 per episode')
  await expect(cards.first()).toContainText('Episodes watched: 1')
  await expect(cards.first()).toContainText('Up next')
  await cards.last().locator('a.title').click()
  await page.getByRole('button', { name: 'Back to library' }).click()
  await expect(cards).toHaveCount(2)
  await page.getByRole('link', { name: 'Books', exact: true }).click()
  await expect(cards.locator('a.title')).toHaveText(['Resume65 routing guide'])
  const views = page.getByRole('group', { name: 'Continue view' })
  await views.getByText('Full queue').click()
  await expect(page.getByText('No matching saved items')).toBeVisible()
  await views.getByText('Revisit').click()
  await expect(page.locator('article[data-item="' + older + '"]')).toBeVisible()
  await page.setViewportSize({ width: 360, height: 760 })
  await expect(views).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  const response = await request.get('/page?later=true&query=Resume65', { headers })
  expect((await response.json()).items.map((i) => i.id)).toEqual([show])
})

test('page progress survives Continue, keyboard corrections, reset and undo on mobile', async ({
  page,
  request,
}) => {
  const title = 'Portable reading guide'
  const id = await add(request, { urls: [], title, media_type: 'book', rating: 'like' })
  await page.setViewportSize({ width: 360, height: 780 })
  await login(page, 'item/' + id)
  const tracker = page.locator('.work-progress')
  const button = (name) => tracker.getByRole('button', { name, exact: true })
  await button('Record progress').press('Enter')
  await tracker.getByLabel('Current page').fill('31')
  await tracker.getByLabel('Total pages').fill('30')
  await tracker.getByLabel('Edition').fill('Second edition')
  await button('Save progress').click()
  await expect(tracker.locator('input:invalid')).toHaveCount(1)
  await expect(tracker.getByLabel('Current page')).toHaveValue('31')
  await tracker.getByLabel('Total pages').fill('120')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  await button('Save progress').press('Enter')
  await expect(tracker).toContainText('Page 31 of 120 · Second edition')
  await expect(page.getByRole('button', { name: 'In progress', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await page.getByRole('button', { name: 'Back to library' }).click()
  await page.getByRole('button', { name: 'Toggle navigation' }).click()
  await page.getByRole('button', { name: 'Continue', exact: true }).click()
  const card = page.locator('article[data-item="' + id + '"]')
  await expect(card).toContainText('Page 31 of 120 · Second edition')
  await card.getByText('Update progress').click()
  await card.getByLabel('Current page').fill('28')
  await card.getByText('Save progress').click()
  await expect(card).toContainText('Page 28 of 120')
  await card.getByText('Update progress').click()
  await card.getByText('Reset progress').click()
  await expect(card.getByText('Record progress')).toBeVisible()
  await page.getByRole('button', { name: 'Undo reading and course progress' }).click()
  await expect(card).toContainText('Page 28 of 120')
  await expect(card.getByRole('button', { name: 'Like', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('course progress keeps stale drafts separate and never converts counts silently', async ({
  page,
  request,
}) => {
  const id = await add(request, { urls: [], title: 'Routing 68', media_type: 'course' })
  await login(page, 'item/' + id)
  const tracker = page.locator('.work-progress')
  await tracker.getByText('Record progress').click()
  await tracker.getByLabel('Completed lessons').fill('6')
  await tracker.getByRole('button', { name: 'Module' }).click()
  await expect(tracker.getByLabel('Completed modules')).toHaveValue('')
  await tracker.getByLabel('Completed modules').fill('3')
  const other = await request.put('/items/' + id + '/progress', {
    headers,
    data: {
      edit_version: 0,
      media_type: 'course',
      progress: { unit: 'lesson', position: 9, edition: 'Fall' },
    },
  })
  expect(other.ok()).toBe(true)
  await tracker.getByText('Save progress').click()
  await expect(tracker.getByLabel('Completed modules')).toHaveValue('3')
  await tracker.getByText('Refresh item').click()
  await expect(tracker).toContainText('9 lessons completed · Fall')
  await tracker.getByText('Load saved progress').click()
  await expect(tracker.getByLabel('Completed lessons')).toHaveValue('9')
  await tracker.getByRole('button', { name: 'Percent' }).click()
  await tracker.getByLabel('Percent complete').fill('100')
  await tracker.getByText('Save progress').click()
  await expect(tracker).toContainText('100% · Fall')
  await expect(page.getByRole('button', { name: 'Completed', exact: true })).toHaveAttribute(
    'aria-pressed',
    'false',
  )
})

test('review sources and combine two copies of one book on a narrow screen', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const book = { title: 'Work identity fixture', media_type: 'book' }
  const id = await add(request, { ...book, urls: [] })
  const other = await add(request, {
    ...book,
    urls: ['https://example.org/identity-fixture'],
    rating: 'like',
  })
  await login(page, 'item/' + id)
  const button = (name) => page.getByRole('button', { name, exact: true })
  await button('Edit details').click()
  await page.getByText('Identity and alternate sources', { exact: true }).click()
  await button('Add alternate source').click()
  const link = 'https://example.org/second-source'
  await page.getByLabel('Alternate URL 1').fill(link)
  await button('Use as primary').click()
  await button('Save details').click()
  await expect(page.getByRole('link', { name: 'Open source' })).toHaveAttribute('href', link)
  await page.getByText('Sources and duplicates · #' + id).click()
  await page.getByLabel('Other item number').fill(String(other))
  await button('Review merge').click()
  const merge = button('Confirm merge into #' + id)
  await expect(merge).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await merge.click()
  await expect(page.getByText('Merged. Undo is available in the recycle bin.')).toBeVisible()
  const saved = await (await request.get('/items/' + id, { headers })).json()
  expect(saved.rating).toBe('like')
  expect(saved.identity.sources).toHaveLength(2)
  const entry = (await (await request.get('/recycle', { headers })).json()).find(
    (r) => r.action === 'merge' && r.summary === '#' + other + ' into #' + id,
  )
  expect((await request.post('/recycle/' + entry.id, { headers })).ok()).toBe(true)
  const restored = await request.get('/items/' + other, { headers })
  expect(restored.ok()).toBe(true)
  expect(await restored.json()).toMatchObject({ id: other, rating: 'like' })
  const kept = await (await request.get('/items/' + id, { headers })).json()
  expect(kept.rating).toBeNull()
  expect(kept.identity.sources).toHaveLength(1)
  expect(kept.identity.sources[0].url).toBe(link)
  await page.reload()
  await expect(page.getByRole('heading', { name: book.title })).toBeVisible()
})

test('a thumbnail opens the original link in a new tab', async ({ page, request, context }) => {
  await context.route('https://example.org/**', (route) =>
    route.fulfill({ contentType: 'text/html', body: 'Original page' }),
  )
  const url = 'https://example.org/thumbnail-original/one'
  const id = await add(request, { urls: [url, url + '-more'], rating: 'neutral' })
  await login(page, 'media/web')
  await page.getByRole('searchbox').fill('thumbnail-original')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(2)
  const card = cards.filter({ has: page.locator(`a.title[href="#/item/${id}"]`) })
  const list = page.url()
  const opens = async (thumbnail) => {
    const [tab] = await Promise.all([context.waitForEvent('page'), thumbnail.click()])
    await expect(tab).toHaveURL(url)
    expect(await tab.evaluate(() => [window.opener, document.referrer])).toEqual([null, ''])
    await tab.close()
  }
  await opens(card.locator('.preview'))
  await expect(page).toHaveURL(list)
  // While links are being selected, a thumbnail only toggles its own link.
  await cards.getByRole('checkbox').first().check()
  await cards.last().locator('.preview').click()
  await expect(page.getByText('2 selected', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await card.locator('.title').click()
  await expect(page.getByRole('heading', { name: url })).toBeVisible()
  // The item page has no title link, so find its thumbnail directly.
  await opens(cards.locator('.preview'))
  expect(context.pages()).toHaveLength(1)
})

test('a thumbnail without an original link opens the item page', async ({ page, request }) => {
  const title = 'Thumbnail without a link'
  const id = await add(request, { urls: [], media_type: 'book', title })
  await login(page, 'media/all')
  await page.getByRole('searchbox').fill(title)
  await expect(page.locator('article')).toHaveCount(1)
  await page.locator('article .preview').click()
  await expect(page).toHaveURL(new RegExp('#/item/' + id + '$'))
  await expect(page.locator('article .preview')).not.toHaveAttribute('href')
})
