import { test, expect } from '@playwright/test'
const likedChannel = 'UC' + 'A'.repeat(22)
const dislikedChannel = 'UC' + 'a'.repeat(22)

test.beforeEach(async ({ request }) => {
  const records = Array.from({ length: 4 }, (_, i) => ({
    url: 'https://youtu.be/0insight00' + i,
    source: 'agent',
    rating: ['like', 'dislike', null, null][i],
    tags: ['Insight test'],
    groups: [],
    title: 'Test pick',
    channel_hint: 'Lab',
    channel_id_hint: [likedChannel, dislikedChannel][i],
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
})

async function openLibrary(page) {
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await expect(page.getByText('Statistics', { exact: true })).toBeVisible()
}

test('distinguishes channel IDs with the same display name and name-only picks', async ({
  page,
}) => {
  await openLibrary(page)
  await page.getByText('Statistics', { exact: true }).click()
  const rows = page.locator('.comparison')
  await expect(rows).toHaveCount(3)
  for (const [identity, rate] of [
    [likedChannel, '100%'],
    [dislikedChannel, '0%'],
    ['No channel ID', '—'],
  ]) {
    const row = rows.filter({ has: page.getByText(identity, { exact: true }) })
    await expect(row.locator('b')).toHaveText('Lab')
    await expect(row.locator(':scope > span')).toHaveText(new RegExp('^' + rate + ' ·'))
  }
  await page.setViewportSize({ width: 360, height: 740 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('statistics are on demand, show denominators and recover after a failed read', async ({
  page,
}) => {
  let requests = 0
  await page.route('**/insights?*', (route) =>
    ++requests === 1
      ? route.fulfill({ status: 503, json: { detail: 'Try later' } })
      : route.continue(),
  )
  await openLibrary(page)
  expect(requests).toBe(0)
  await page.getByText('Statistics', { exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('Try later')
  await page.getByText('Retry', { exact: true }).click()
  await expect(page.locator('.metric').first()).toContainText('50%')
  await expect(page.locator('.metric').first()).toContainText('1 / 2')
  await page.getByRole('group', { name: 'Compare' }).getByText('Tag', { exact: true }).click()
  await expect(page.locator('.comparison')).toContainText('Insight test')
  await expect(page.locator('.comparison .channel-id')).toHaveCount(0)
  await page.setViewportSize({ width: 360, height: 740 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})
