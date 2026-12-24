import { test, expect } from '@playwright/test'
import { openActions } from './cards'

test.use({ reducedMotion: 'reduce', viewport: { width: 1366, height: 768 } })

const headers = { Authorization: 'Bearer test-owner' }
const inserted = []
test.afterEach(async ({ request }) => {
  const ids = inserted.splice(0)
  if (ids.length) await request.post('/bulk', { headers, data: { action: 'delete', ids } })
})
async function add(request, data) {
  const response = await request.post('/items', { headers, data: { urls: [], ...data } })
  expect(response.ok()).toBe(true)
  const [{ id }] = await response.json()
  inserted.push(id)
  return id
}
async function login(page, path = '') {
  await page.goto('/#/' + path)
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library' }).click()
  await expect(page.getByRole('banner')).toBeVisible()
}
async function expectNoOverflow(page, width) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
  expect(overflow, 'overflow at ' + width).toBeLessThanOrEqual(0)
}
const stops = (card) =>
  card.evaluate(
    (element) =>
      [...element.querySelectorAll('a,button,input,select,summary')].filter(
        (node) => node.tabIndex >= 0 && node.checkVisibility(),
      ).length,
  )

test('cards need few keyboard stops and the item page shows every action', async ({
  page,
  request,
}) => {
  const id = await add(request, { title: 'Layout card', media_type: 'book', tags: ['Layout'] })
  await login(page)
  await page.getByRole('searchbox').fill('Layout card')
  const card = page.locator('article')
  await expect(card).toHaveCount(1)
  expect(await stops(card)).toBeLessThanOrEqual(8)
  // The rating strip is one stop. Arrow keys reach the other buttons and wrap around.
  await card.getByRole('button', { name: 'Like', exact: true }).focus()
  await page.keyboard.press('ArrowRight')
  await expect(card.getByRole('button', { name: 'Neutral' })).toBeFocused()
  await page.keyboard.press('End')
  await expect(card.getByRole('button', { name: 'Dismissed' })).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect(card.getByRole('button', { name: 'Like', exact: true })).toBeFocused()
  await page.keyboard.press('Home')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('Enter')
  await expect(card.getByRole('button', { name: 'Read', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await card.getByText('More actions').focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('Tab')
  await expect(card.getByRole('button', { name: 'Edit details' })).toBeFocused()
  for (const name of ['Add tags', 'Groups (0)', 'Move to recycle bin'])
    await expect(card.getByRole('button', { name })).toBeVisible()
  await page.goto('/#/item/' + id)
  await expect(page.getByRole('heading', { name: 'Layout card' })).toBeVisible()
  for (const name of ['Edit details', 'Add tags', 'Groups (0)', 'Move to recycle bin'])
    await expect(page.getByRole('button', { name })).toBeVisible()
  await expect(page.getByText('More actions')).toHaveCount(0)
})

test('list view fits six items and keeps their actions', async ({ page, request }) => {
  for (let n = 0; n < 8; n++)
    await add(request, {
      urls: ['https://example.org/compact/' + n],
      title:
        'Compact row ' + n + ' with a title that is much too long to fit on one line '.repeat(2),
      media_type: 'article',
      tags: ['Compact', 'Rows'],
    })
  await login(page)
  await page.getByRole('searchbox').fill('Compact row')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(8)
  await page.getByRole('button', { name: 'List view' }).click()
  const fit = () =>
    cards.evaluateAll(
      (rows) => rows.filter((row) => row.getBoundingClientRect().bottom <= innerHeight).length,
    )
  expect(await fit()).toBeGreaterThanOrEqual(6)
  const row = cards.nth(1)
  await openActions(row)
  await row.getByRole('button', { name: 'Edit details' }).click()
  await expect(page.getByRole('dialog').getByLabel('Library title')).toHaveValue(/^Compact row 6/)
  await page.keyboard.press('Escape')
  await row.getByRole('checkbox').check()
  await expect(page.getByRole('region', { name: 'Selected links' })).toContainText('1 selected')
  // Narrow windows wrap the controls instead of overflowing, also with the longest status.
  await row.getByRole('button', { name: 'In progress' }).click()
  const status = row.getByRole('button', { name: 'In progress' })
  await expect(status).toHaveAttribute('aria-pressed', 'true')
  expect((await status.boundingBox()).height).toBeLessThan(40)
  for (const width of [1200, 1199, 1024, 910, 880, 850, 841]) {
    await page.setViewportSize({ width, height: 768 })
    // The open navigation leaves the least room for the rows.
    await expect(page.locator('aside')).toBeVisible()
    await expectNoOverflow(page, width)
  }
  for (const width of [840, 760, 701, 700, 360]) {
    await page.setViewportSize({ width, height: 768 })
    await expectNoOverflow(page, width)
  }
})

test('phones keep comments, tags and reasons in list view', async ({ page, request }) => {
  const id = await add(request, {
    title: 'Phone list note',
    media_type: 'book',
    tags: ['Phone tag'],
  })
  const saved = await request.put('/items/' + id + '/comment', {
    headers,
    data: { user_comment: 'My phone note', feedback: [] },
  })
  expect(saved.ok()).toBe(true)
  await login(page)
  await page.getByRole('searchbox').fill('Phone list note')
  await page.getByRole('button', { name: 'List view' }).click()
  const card = page.locator('article')
  await expect(card).toHaveCount(1)
  for (const [width, visible] of [
    [1366, false],
    [701, false],
    [700, true],
    [390, true],
  ]) {
    await page.setViewportSize({ width, height: 768 })
    await expect(card.getByText('My phone note')).toBeVisible({ visible })
    await expect(card.getByRole('button', { name: /^Browse tag phone tag/i })).toBeVisible({
      visible,
    })
  }
})

test('empty media types move into a menu and stay reachable', async ({ page, request }) => {
  await add(request, { title: 'Only book here', media_type: 'book' })
  await login(page, 'media/podcast')
  const pages = page.getByRole('navigation', { name: 'Media pages' })
  // A bookmarked page stays visible while it is open, even without items.
  await expect(pages.getByRole('link', { name: 'Podcasts' })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await expect(pages.getByRole('link', { name: 'Books', exact: true })).toBeVisible()
  await pages.getByRole('link', { name: 'All media' }).click()
  await expect(pages.getByRole('link', { name: 'Podcasts' })).toBeHidden()
  await pages.getByText('More types').click()
  await pages.getByRole('link', { name: 'Podcasts' }).click()
  await expect(page).toHaveURL(/#\/media\/podcast$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Podcasts')
  await expect(pages.locator('.drop-menu')).not.toHaveAttribute('open', '')
  const options = page.getByLabel('View options')
  await options.click()
  await expect(page.getByRole('button', { name: 'Pages', exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'Pages', exact: true })).toBeHidden()
  await expect(options).toBeFocused()
})

test('menus stay inside narrow screens', async ({ page, request }) => {
  await add(request, { title: 'Narrow menu book', media_type: 'book' })
  await login(page)
  const pages = page.getByRole('navigation', { name: 'Media pages' })
  for (const width of [320, 340, 360, 370, 390, 700, 1366]) {
    await page.setViewportSize({ width, height: 800 })
    await page.getByLabel('View options').click()
    for (const name of ['Infinite scroll', 'Pages', 'System', 'Light', 'Dark'])
      await expect(
        page.locator('.view-menu').getByRole('button', { name, exact: true }),
        name + ' at ' + width,
      ).toBeInViewport({ ratio: 1 })
    await page.keyboard.press('Escape')
    // Phones show one type dropdown instead of these links.
    if (!(await pages.isVisible())) continue
    await pages.getByText('More types').click()
    for (const link of await pages.locator('.popover a').all())
      await expect(link, 'More types at ' + width).toBeInViewport({ ratio: 1 })
    await page.keyboard.press('Escape')
  }
  // A menu that is already open follows a change of the window size.
  await page.getByLabel('View options').click()
  await page.setViewportSize({ width: 360, height: 800 })
  await expect(page.getByRole('button', { name: 'Infinite scroll' })).toBeInViewport({ ratio: 1 })
})

test('open row actions close like the other menus', async ({ page, request }) => {
  for (const n of [1, 2, 3, 4])
    await add(request, { title: 'Floating row ' + n, media_type: 'book' })
  await login(page)
  await page.getByRole('searchbox').fill('Floating row')
  await page.getByRole('button', { name: 'List view' }).click()
  const cards = page.locator('article')
  await expect(cards).toHaveCount(4)
  const open = page.locator('details.more[open]')
  const [first, second] = [cards.nth(0), cards.nth(1)]

  // One Escape closes the panel and keeps the selection, also when focus is on the page body.
  await second.getByRole('checkbox').check()
  for (const blur of [false, true]) {
    await openActions(first)
    if (blur) await page.evaluate(() => document.activeElement.blur())
    else await first.getByRole('button', { name: 'Edit details' }).focus()
    await page.keyboard.press('Escape')
    await expect(open).toHaveCount(0)
    await expect(first.getByText('More actions')).toBeFocused()
    await expect(second.getByRole('checkbox')).toBeChecked()
  }
  await page.keyboard.press('Escape')
  await expect(second.getByRole('checkbox')).not.toBeChecked()

  await openActions(first)
  await page.getByRole('heading', { level: 1 }).click()
  await expect(open).toHaveCount(0)
  await openActions(second)
  await openActions(first)
  await expect(open).toHaveCount(1)
  await expect(first.locator('details.more')).toHaveAttribute('open', '')
  // Moving on with the keyboard closes the panel as well.
  await second
    .getByRole('link', { name: /^Floating row/ })
    .last()
    .focus()
  await expect(open).toHaveCount(0)
  // Both also work before the browser has reported that the panel opened.
  for (const leave of ['focus', 'Escape', 'pointer']) {
    await page.evaluate(async (leave) => {
      const [row, next] = document.querySelectorAll('article')
      row.querySelector('details.more > summary').focus()
      row.querySelector('details.more > summary').click()
      await Promise.resolve()
      if (leave === 'focus') next.querySelector('a.title').focus()
      else if (leave === 'pointer')
        next.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
      else
        document.activeElement.dispatchEvent(
          new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
        )
    }, leave)
    await expect(open, leave).toHaveCount(0)
  }

  // The panel stays open while its own controls work, and after its dialog closes.
  await openActions(first)
  await first.getByText('Groups (0)').click()
  await expect(first.getByRole('button', { name: 'New group' })).toBeVisible()
  const edit = first.getByRole('button', { name: 'Edit details' })
  await edit.click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(edit).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(open).toHaveCount(0)

  // In the grid the card grows instead, so several can stay open.
  await page.getByRole('button', { name: 'Grid view' }).click()
  await openActions(first)
  await openActions(second)
  await expect(open).toHaveCount(2)
})

test('the theme follows the system until the owner chooses one', async ({ page }) => {
  const background = () =>
    page.evaluate(() => getComputedStyle(document.body.parentNode).backgroundColor)
  const light = 'rgb(255, 255, 255)'
  await page.emulateMedia({ colorScheme: 'light' })
  await login(page)
  expect(await background()).toBe(light)
  await page.emulateMedia({ colorScheme: 'dark' })
  expect(await background()).not.toBe(light)
  await page.getByLabel('View options').click()
  await page.getByRole('button', { name: 'Light', exact: true }).click()
  expect(await background()).toBe(light)
  await page.reload()
  expect(await background()).toBe(light)
  await page.getByLabel('View options').click()
  await page.getByRole('button', { name: 'System', exact: true }).click()
  expect(await background()).not.toBe(light)
})

test('slash focuses search and tab titles name the page', async ({ page, request }) => {
  const id = await add(request, { title: 'Titled work', media_type: 'book' })
  await login(page)
  await expect(page).toHaveTitle('All media · media-recs')
  const search = page.getByRole('searchbox')
  await page.keyboard.press('/')
  await expect(search).toBeFocused()
  await expect(search).toHaveValue('')
  await page.keyboard.type('a/b')
  await expect(search).toHaveValue('a/b')
  await search.fill('Titled work')
  await expect(page.locator('article')).toHaveCount(1)
  // A checkbox takes no text, so the shortcut also works after selecting a card.
  for (const box of [page.locator('article input'), page.getByLabel('Select loaded')]) {
    await box.click()
    await expect(box).toBeFocused()
    await page.keyboard.press('/')
    await expect(search).toBeFocused()
    await expect(search).toHaveValue('Titled work')
  }
  await search.fill('')
  await page.getByRole('button', { name: 'Add media' }).click()
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('/')
  await expect(search).not.toBeFocused()
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: 'Books', exact: true }).click()
  await expect(page).toHaveTitle('Books · media-recs')
  await page.goto('/#/item/' + id)
  await expect(page).toHaveTitle('Titled work · media-recs')
  await page.goBack()
  await expect(page).toHaveTitle('Books · media-recs')
  await page.getByRole('button', { name: 'Lock library' }).click()
  await expect(page.getByLabel('Owner key')).toBeVisible()
  await expect(page).toHaveTitle('media-recs')
})

test('unanswered page previews leave connections free for other covers', async ({
  page,
  request,
}) => {
  const previews = []
  for (let n = 0; n < 7; n++)
    previews.push(
      await add(request, { title: 'Slow cover page ' + n, urls: ['https://example.org/slow' + n] }),
    )
  const video = await add(request, {
    title: 'Slow cover video',
    urls: ['https://youtu.be/slowcover01'],
  })
  await page.route(/\/(library|page)\?/, async (route) => {
    const response = await route.fetch()
    const data = await response.json()
    if (data.settings) data.settings.automatic = 1
    for (const item of data.items)
      if (previews.includes(item.id)) item.metadata.thumbnail = 'https://slow.example/a.png'
    await route.fulfill({ response, json: data })
  })
  // Covers load when they are visible, so make room for every row.
  await page.setViewportSize({ width: 1366, height: 2400 })
  // Leaving a view cancels its requests, so count only the open ones.
  const open = new Map()
  let videoAsked = false
  page.on('requestfailed', (canceled) => open.delete(canceled))
  await page.route('**/items/*/thumbnail', (route) => {
    if (!route.request().url().includes(`/items/${video}/`)) return open.set(route.request(), route)
    videoAsked = true
    return route.fulfill({ status: 204 })
  })
  const answer = async () => {
    const [[asked, route]] = open
    open.delete(asked)
    await route.fulfill({ status: 503 })
    return asked.url()
  }
  await login(page)
  await page.getByRole('button', { name: 'List view' }).click()
  await page.getByRole('searchbox').fill('Slow cover')
  await expect(page.locator('article')).toHaveCount(8)
  await expect.poll(() => videoAsked).toBe(true)
  await expect.poll(() => open.size).toBe(3)
  // Leaving the results drops the queue and frees the slots.
  await page.getByRole('searchbox').fill('Slow cover page 1')
  await expect(page.locator('article')).toHaveCount(1)
  await expect.poll(() => open.size).toBe(1)
  await page.getByRole('searchbox').fill('Slow cover')
  await expect(page.locator('article')).toHaveCount(8)
  await expect.poll(() => open.size).toBe(3)
  // Each answer makes room for the next preview, also after a failure.
  const answered = new Set()
  for (let n = 0; n < previews.length; n++) {
    await expect.poll(() => open.size).toBe(Math.min(3, previews.length - n))
    answered.add(await answer())
  }
  expect(answered.size).toBe(previews.length)
})

test('random order can be reshuffled and statistics cover owner items', async ({
  page,
  request,
}) => {
  for (let n = 0; n < 8; n++)
    await add(request, {
      title: 'Shuffle work ' + n,
      creator: 'Shuffle Author',
      media_type: 'book',
      rating: 'like',
      tags: ['web', 'constructor'],
    })
  await login(page)
  await page.getByRole('searchbox').fill('Shuffle work')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(8)
  const seeds = []
  page.on('request', (r) => {
    const url = new URL(r.url())
    if (url.searchParams.get('sort') === 'Random') seeds.push(url.searchParams.get('seed'))
  })
  await expect(page.getByRole('button', { name: 'Shuffle again' })).toHaveCount(0)
  await page.getByLabel('Sort').selectOption('Random')
  await expect.poll(() => new Set(seeds).size).toBe(1)
  await expect(cards).toHaveCount(8)
  await page.getByRole('button', { name: 'Shuffle again' }).click()
  await expect.poll(() => new Set(seeds).size).toBe(2)
  await expect(cards).toHaveCount(8)
  await page.getByRole('button', { name: 'Statistics' }).click()
  const own = page.getByRole('region', { name: 'Your library' })
  await expect(own).toContainText('added by you')
  await expect(own.locator('li').filter({ hasText: 'Shuffle Author' })).toContainText('8 of 8')
  // A tag keeps its own name, also when a media type has the same one.
  const tags = own.locator('.sections > div').filter({ hasText: 'Most liked tags' })
  for (const tag of ['web', 'constructor'])
    await expect(
      tags.locator('.label').filter({ hasText: new RegExp('^' + tag + '$') }),
    ).toHaveCount(1)
  await page.setViewportSize({ width: 360, height: 740 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('a finished date is recorded, corrected, undone and used to sort and filter', async ({
  page,
  request,
}) => {
  for (const title of ['Finish first', 'Finish second'])
    await add(request, { title, creator: 'Finish Author', media_type: 'book' })
  await login(page)
  await page.getByRole('searchbox').fill('Finish Author')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(2)
  const first = cards.filter({ hasText: 'Finish first' })
  const second = cards.filter({ hasText: 'Finish second' })
  const field = (card) => card.getByLabel('Finished on')
  await openActions(first)
  await expect(field(first)).toHaveCount(0)
  await first.getByRole('button', { name: 'Read', exact: true }).click()
  await openActions(first)
  const today = await field(first).inputValue()
  expect(today).toMatch(/^\d{4}-\d\d-\d\d$/)
  await field(first).fill('2024-05-06')
  await first.getByRole('button', { name: 'Save date' }).click()
  await expect(first.getByRole('button', { name: 'Save date' })).toBeDisabled()
  await expect(field(first)).toHaveValue('2024-05-06')
  await page.getByRole('button', { name: /^Undo .*finished date/ }).click()
  await expect(field(first)).toHaveValue(today)
  await field(first).fill('2024-05-06')
  await first.getByRole('button', { name: 'Save date' }).click()
  await second.getByRole('button', { name: 'Read', exact: true }).click()
  await page.getByLabel('Sort').selectOption('Finished')
  await expect(cards.first()).toContainText('Finish second')
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  await page
    .getByRole('group', { name: 'Date' })
    .getByRole('button', { name: 'finished', exact: false })
    .click()
  await page.getByLabel('Finished through').fill('2024-12-31')
  await expect(cards).toHaveCount(1)
  await expect(first).toBeVisible()
  await openActions(first)
  await first.getByRole('button', { name: 'Clear date' }).click()
  await expect(page.getByText('No matching items')).toBeVisible()
})
