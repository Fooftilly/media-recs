import { expect, test } from '@playwright/test'

async function openFilters(page, type) {
  await page.goto('/#/media/' + type)
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library' }).click()
  await page.locator('button.filters').click()
  return page.locator('.settings')
}

test('media scopes label the shared credit and completion filters', async ({ page }) => {
  const panel = await openFilters(page, 'book')
  for (const [type, credit, completed] of [
    ['book', 'Author', 'Read'],
    ['reading', 'Author', 'Read'],
    ['paper', 'Author', 'Read'],
    ['film', 'Director', 'Watched'],
    ['tv_show', 'Creator', 'Watched'],
    ['music', 'Artist', 'Listened'],
    ['podcast', 'Creator', 'Listened'],
    ['course', 'Instructor', 'Completed'],
    ['video', 'Channel', 'Watched'],
    ['all', 'Creator or channel', 'Completed'],
  ]) {
    if (type !== 'book') {
      await page.goto('/#/media/' + type)
      await expect(panel).toBeHidden()
      await page.locator('button.filters').click()
    }
    await expect(panel.getByLabel(credit, { exact: true })).toBeVisible()
    await expect(
      panel
        .getByRole('group', { name: 'Status', exact: true })
        .getByRole('button', { name: completed, exact: true }),
    ).toBeVisible()
    const broadcast = panel.getByText('Replays', { exact: true })
    if (['video', 'all'].includes(type)) await expect(broadcast).toBeVisible()
    else await expect(broadcast).toBeHidden()
  }
})

test('keyboard language choice, saved filters, empty results and scoped reset', async ({
  page,
  request,
}) => {
  const response = await request.post('/import', {
    headers: { Authorization: 'Bearer test-owner' },
    data: {
      mode: 'merge',
      format: 'json',
      text: JSON.stringify({
        version: 'yt-recs/1',
        groups: [],
        rules: [],
        items: [
          {
            url: 'https://example.org/lang37',
            media_type: 'book',
            title: 'Island history',
            creator: 'Jane Hill',
            metadata: { language: 'en-GB' },
            status: 'watched',
          },
          {
            url: 'https://example.org/lang37fr',
            media_type: 'book',
            title: 'River history',
            creator: 'Jane Hill',
            metadata: { language: 'fr' },
            status: 'watched',
          },
        ],
      }),
    },
  })
  expect(response.ok()).toBeTruthy()
  const panel = await openFilters(page, 'book')
  await panel.getByLabel('Author', { exact: true }).fill('Jane Hill')
  await panel.getByRole('button', { name: 'Read', exact: true }).click()
  const code = panel.getByLabel('Language code', { exact: true })
  await code.fill('English')
  await code.press('ArrowDown')
  await code.press('Enter')
  await expect(code).toHaveValue('en')
  const titles = page.locator('article .title')
  await expect(titles).toHaveText(['Island history'])
  await code.fill('en-GB')
  await expect(titles).toHaveText(['Island history'])
  await panel.getByPlaceholder('Shortcut name').fill('British books')
  await panel.getByRole('button', { name: 'Save search' }).click()
  const shortcut = page.getByRole('button', { name: 'British books', exact: true })
  await expect(shortcut).toBeVisible()
  await code.fill('x-private')
  await expect(page.getByText('No matching items')).toBeVisible()
  await page.getByText('More types').click()
  await page.getByRole('link', { name: 'Music', exact: true }).click()
  await expect(page.locator('button.filters')).toContainText('3')
  await page.locator('button.filters').click()
  await expect(panel.getByLabel('Artist', { exact: true })).toHaveValue('Jane Hill')
  await expect(code).toHaveValue('x-private')
  await shortcut.click()
  await expect(page).toHaveURL(/#\/media\/book$/)
  await expect(titles).toHaveText(['Island history'])
  await page.locator('button.filters').click()
  await expect(code).toHaveValue('en-GB')
  await panel.getByRole('button', { name: 'Reset filters' }).click()
  await expect(code).toHaveValue('')
  await expect(page.locator('button.filters')).toHaveText('Filters')
  await expect(page).toHaveURL(/#\/media\/book$/)
  await expect(titles).toContainText([/history/, /history/])
})

test('narrow language suggestions and active source filters stay usable across pages', async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 780 })
  const panel = await openFilters(page, 'music')
  const code = panel.getByRole('combobox', { name: 'Language code' })
  await code.fill('en_GB')
  await panel.getByRole('option', { name: /en-GB$/ }).click()
  await expect(code).toHaveValue('en-GB')
  await code.press('ArrowDown')
  await expect(code).toHaveAttribute('aria-expanded', 'true')
  await code.press('Escape')
  await expect(code).toHaveAttribute('aria-expanded', 'false')
  await expect(code).toHaveValue('en-GB')
  await panel.locator('summary').filter({ hasText: 'Advanced filters' }).click()
  await panel.getByText('Replays', { exact: true }).click()
  await panel.getByRole('button', { name: 'Close panel' }).click()
  await page.goto('/#/media/paper')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Papers')
  await page.getByRole('button', { name: 'Review source filters' }).click()
  await expect(panel.getByText('Replays', { exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(panel.getByText('Replays', { exact: true })).toBeVisible()
  await panel.locator('summary').filter({ hasText: 'Advanced filters' }).click()
  await expect(panel.getByText('Replays', { exact: true })).toBeHidden()
  await page.getByRole('button', { name: 'Review source filters' }).click()
  await expect(panel.locator('summary').filter({ hasText: 'Advanced filters' })).toBeFocused()
  await expect(panel.getByText('Replays', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Clear source filters' }).click()
  await expect(code).toHaveValue('en-GB')
  await expect(page.locator('button.filters')).toHaveText('Filters 1')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
})
