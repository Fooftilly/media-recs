import { test, expect } from '@playwright/test'
test('filter saved video metadata and transcripts on mobile and reset', async ({
  page,
  request,
}) => {
  const items = [1, 2].map((i) => ({
    url: 'https://youtu.be/00discover' + i,
    title: 'Router demo ' + i,
    metadata: {
      duration_seconds: 10 * 60 + i - 1,
      language: 'en-GB',
      published: '2025-05-01',
      live_status: 'was_live',
    },
    transcript: i === 1 ? 'A field test' : null,
  }))
  const result = await request.post('/import', {
    headers: { Authorization: 'Bearer test-owner' },
    data: {
      format: 'json',
      mode: 'merge',
      text: JSON.stringify({ version: 'yt-recs/1', items, rules: [], groups: [] }),
    },
  })
  expect(result.ok()).toBe(true)
  await page.setViewportSize({ width: 390, height: 820 })
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  const panel = page.locator('.settings')
  await panel.getByRole('group', { name: 'Date', exact: true }).getByText('Published').click()
  await panel.getByLabel('Published from').fill('2025-05-01')
  await panel.getByLabel('Language code').fill('en')
  await panel.getByText('Replays').click()
  await panel.getByLabel('Max minutes').fill('10')
  await panel.getByLabel('Saved transcript contains').fill('field')
  await expect(page.locator('article a.title')).toHaveText('Router demo 1')
  await panel.getByText('Missing', { exact: true }).click()
  await expect(panel.getByLabel('Saved transcript contains')).toBeDisabled()
  await expect(page.getByText('No matching items')).toBeVisible()
  await panel.getByText('Reset filters').click()
  await expect(page.locator('article a.title').filter({ hasText: 'Router demo' })).toHaveCount(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})
