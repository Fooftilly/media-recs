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
  // Narrow windows wrap the controls instead of overflowing.
  for (const width of [1024, 760, 360]) {
    await page.setViewportSize({ width, height: 768 })
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
    expect(overflow).toBeLessThanOrEqual(0)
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
