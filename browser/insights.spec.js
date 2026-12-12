import { test, expect } from '@playwright/test'
test('statistics are on demand, show denominators and recover after a failed read', async ({
  page,
  request,
}) => {
  const records = Array.from({ length: 4 }, (_, i) => ({
    url: 'https://youtu.be/0insight00' + i,
    source: 'agent',
    rating: ['like', 'dislike', null, null][i],
    tags: ['Insight test'],
    groups: [],
    title: 'Test pick',
  }))
  const result = await request.post('/import', {
    headers: { Authorization: 'Bearer test-owner' },
    data: {
      format: 'json',
      mode: 'merge',
      text: JSON.stringify({ version: 'yt-recs/1', items: records, rules: [], groups: [] }),
    },
  })
  expect(result.ok()).toBe(true)
  let requests = 0
  await page.route('**/insights?*', (route) =>
    ++requests === 1
      ? route.fulfill({ status: 503, json: { detail: 'Try later' } })
      : route.continue(),
  )
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await expect(page.getByText('Statistics', { exact: true })).toBeVisible()
  expect(requests).toBe(0)
  await page.getByText('Statistics', { exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('Try later')
  await page.getByText('Retry', { exact: true }).click()
  await expect(page.locator('.metric').first()).toContainText('50%')
  await expect(page.locator('.metric').first()).toContainText('1 / 2')
  await page.getByRole('group', { name: 'Compare' }).getByText('Tag', { exact: true }).click()
  await expect(page.locator('.comparison')).toContainText('Insight test')
  await page.setViewportSize({ width: 360, height: 740 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})
