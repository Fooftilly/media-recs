import { Buffer } from 'node:buffer'
import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { openActions } from './cards'

// Scan stable states rather than transient opacity during reveal animations.
test.use({ reducedMotion: 'reduce' })

async function audit(page, state) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa', 'best-practice'])
    .analyze()
  expect(
    violations.map(({ id, impact, nodes }) => ({
      id,
      impact,
      elements: nodes.map(({ target, failureSummary }) => ({ target, failureSummary })),
    })),
    state,
  ).toEqual([])
}

async function login(page) {
  await page.goto('/')
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library' }).click()
  await expect(page.getByRole('banner')).toBeVisible()
}

test('accessibility of login, library, filters and editor on desktop', async ({
  page,
  request,
}) => {
  const response = await request.post('/items', {
    headers: { Authorization: 'Bearer test-owner' },
    data: {
      urls: ['https://example.org/accessibility-guide'],
      title: 'Accessibility guide',
      tags: ['Accessibility'],
    },
  })
  expect(response.ok()).toBe(true)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Open your library' })).toBeVisible()
  await audit(page, 'login')
  await login(page)
  await page.getByLabel('Search', { exact: true }).fill('Accessibility guide')
  await expect(page.locator('article')).toHaveCount(1)
  await expect(page.locator('.preview')).toHaveAccessibleName(/Accessibility guide/)
  await audit(page, 'library with a tagged media card')
  await page.getByRole('button', { name: 'List view' }).click()
  await expect(page.locator('article.compact')).toHaveCount(1)
  for (const width of [1366, 900, 390]) {
    await page.setViewportSize({ width, height: 768 })
    await audit(page, 'list view at ' + width)
    await openActions(page.locator('article'))
    await audit(page, 'list view with open actions at ' + width)
  }
  await page.setViewportSize({ width: 1280, height: 720 })
  await page.getByRole('button', { name: 'Grid view' }).click()
  const select = page.getByLabel('Select loaded')
  await select.check()
  await expect(page.getByRole('region', { name: 'Selected links' })).toBeVisible()
  await audit(page, 'bulk selection')
  await select.uncheck()
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  await expect(page.getByLabel('Tag', { exact: true })).toBeVisible()
  await audit(page, 'filters expanded')
  const language = page.getByRole('combobox', { name: 'Language code' })
  await language.fill('English')
  await language.press('ArrowDown')
  await expect(page.getByRole('option', { name: 'English · en', exact: true })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await audit(page, 'language suggestions expanded')
  await language.clear()
  await expect(page.locator('article')).toHaveCount(1)
  await page.getByRole('button', { name: 'Close panel' }).click()
  await page.getByRole('button', { name: 'Add media', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Add media' })).toBeVisible()
  const dialog = page.getByRole('dialog', { name: 'Add media' })
  await audit(page, 'add media dialog')
  const tagInput = dialog.getByRole('combobox', { name: 'Tags, separated by commas' })
  await tagInput.fill('Access')
  await expect(dialog.getByRole('option', { name: 'Accessibility', exact: true })).toBeVisible()
  await tagInput.press('ArrowDown')
  await expect(tagInput).toHaveAttribute('aria-activedescendant', /.+/)
  await audit(page, 'tag suggestions expanded')
  await tagInput.press('Enter')
  await expect(tagInput).toHaveValue('Accessibility, ')
  await dialog.getByPlaceholder('https://…').fill('https://example.org/a11y-save')
  await dialog.getByRole('button', { name: 'Save links' }).click()
  await expect(dialog).toBeHidden()
  const status = page.getByRole('status').filter({ hasText: '1 added' })
  await expect(status).toBeVisible()
  await audit(page, 'successful save status')
})

test('narrow-screen accessibility, keyboard focus and dialog dismissal', async ({
  page,
  request,
}) => {
  const response = await request.post('/items', {
    headers: { Authorization: 'Bearer test-owner' },
    data: { urls: ['https://example.org/a11y-narrow'], title: 'Narrow screen guide' },
  })
  expect(response.ok()).toBe(true)
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page)
  await page.getByLabel('Search', { exact: true }).fill('Narrow screen guide')
  await expect(page.locator('article')).toHaveCount(1)
  const navigation = page.getByRole('button', { name: 'Toggle navigation' })
  await navigation.focus()
  await page.keyboard.press('Enter')
  await expect(navigation).toHaveAttribute('aria-expanded', 'true')
  await expect(page.locator('aside')).toBeVisible()
  await audit(page, 'narrow navigation expanded')
  await page.keyboard.press('Enter')
  await expect(navigation).toHaveAttribute('aria-expanded', 'false')
  const add = page.getByRole('button', { name: 'Add media', exact: true })
  // Reach the action with the keyboard, so :focus-visible reflects keyboard modality.
  await page.keyboard.press('Tab')
  await expect(page.getByRole('searchbox', { name: 'Search' })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Refresh' })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(add).toBeFocused()
  const outline = await add.evaluate((el) => {
    const style = getComputedStyle(el)
    return { style: style.outlineStyle, width: style.outlineWidth }
  })
  expect(outline.style).not.toBe('none')
  expect(parseFloat(outline.width)).toBeGreaterThanOrEqual(2)
  const box = await add.boundingBox()
  expect(box.width).toBeGreaterThanOrEqual(24)
  expect(box.height).toBeGreaterThanOrEqual(24)
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog', { name: 'Add media' })
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('textarea').first()).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(dialog.getByLabel('Title or topic')).toBeFocused()
  await audit(page, 'narrow editor')
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect(add).toBeFocused()
})

test('import an archive through the owner interface', async ({ page }) => {
  await login(page)
  await page.getByRole('button', { name: 'Library tools', exact: true }).click()
  const panel = page.locator('.settings')
  await expect(panel.getByRole('heading', { name: 'Import and export' })).toBeVisible()
  await audit(page, 'import and companion configuration')
  await panel.getByLabel('Choose archive').setInputFiles({
    name: 'a11y-import.json',
    mimeType: 'application/json',
    buffer: Buffer.from(
      JSON.stringify({
        version: 'yt-recs/1',
        groups: [],
        rules: [],
        items: [{ url: 'https://example.org/accessible-import', title: 'Accessible import' }],
      }),
    ),
  })
  await panel.getByRole('button', { name: 'Preview file', exact: true }).click()
  const accept = panel.getByRole('button', { name: 'Import selected (1)' })
  await expect(accept).toBeEnabled()
  await audit(page, 'review imported rows')
  await accept.click()
  await expect(page.getByRole('status').filter({ hasText: '1 added · 0 existing' })).toBeVisible()
  await page.getByRole('button', { name: 'Close panel' }).click()
  await page.getByRole('searchbox', { name: 'Search' }).fill('Accessible import')
  await expect(page.locator('article a.title')).toHaveText('Accessible import')
})

test('review CSV imports, map feedback and repair a row on mobile', async ({ page, request }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page)
  await page.getByRole('button', { name: 'Toggle navigation' }).click()
  await page.getByRole('button', { name: 'Library tools', exact: true }).click()
  const panel = page.locator('.settings')
  const button = (name) => panel.getByRole('button', { name, exact: true })
  const headers = { Authorization: 'Bearer test-owner' }
  const query = async () =>
    (await (await request.get('/page', { headers, params: { query: 'Mapper fixture' } })).json())
      .items
  await panel.getByLabel('Choose archive').setInputFiles({
    name: 'outside.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      'Website,Name,Kind,Stars,Read,Tags\nhttps://example.org/outside,Mapper fixture A,book,5,Yes,"[""Books"",""History""]"\ninvalid,Mapper fixture B,book,,Yes,[]\nhttps://example.org/unused,Mapper fixture C,book,,Yes,',
    ),
  })
  await button('Preview file').click()
  await panel.getByText('Map CSV columns', { exact: true }).click()
  const columns = panel.locator('details').filter({ hasText: 'Map CSV columns' })
  await columns.getByRole('combobox', { name: 'URL', exact: true }).selectOption('Website')
  await columns.getByRole('combobox', { name: 'Media type', exact: true }).selectOption('Kind')
  await panel.getByText('Map CSV columns', { exact: true }).click()
  await panel.getByText('Map type, rating and status values').click()
  await panel.getByLabel('Rating · 5').selectOption('like')
  await panel.getByLabel('Status · Yes').selectOption('watched')
  await panel.getByText('Map type, rating and status values').click()
  await button('Recheck rows').click()
  await expect(button('Invalid · 1')).toBeVisible()
  expect(await query()).toHaveLength(0)
  await panel.getByLabel('Select row 3').uncheck()
  await panel.getByText('Correct row 2').click()
  const row = panel.locator('details').filter({ hasText: 'Correct row 2' })
  await row.getByLabel('URL', { exact: true }).fill('https://example.org/repaired')
  await expect(button('Import selected (1)')).toBeDisabled()
  await button('Recheck rows').click()
  await expect(button('Import selected (2)')).toBeEnabled()
  await expect(panel.getByLabel('Select row 3')).not.toBeChecked()
  await expect(panel.getByText('book · like · watched')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await audit(page, 'mapped CSV import')
  await button('Import selected (2)').click()
  await expect(page.getByRole('status').filter({ hasText: '2 added' })).toBeVisible()
  const items = await query()
  expect(items).toHaveLength(2)
  expect(items.find((i) => i.title === 'Mapper fixture A')).toMatchObject({
    tags: ['Books', 'History'],
    rating: 'like',
    status: 'watched',
    media_type: 'book',
  })
  expect(items.find((i) => i.title === 'Mapper fixture B')).toMatchObject({
    tags: [],
    rating: null,
    url: 'https://example.org/repaired',
  })
  expect(
    (
      await request.post('/bulk', {
        headers,
        data: { action: 'delete', ids: items.map((i) => i.id) },
      })
    ).ok(),
  ).toBe(true)
})
