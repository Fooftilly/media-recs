import { test, expect } from '@playwright/test'

test('block a channel by ID and a site from saved items, then remove the rules', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const id = 'UC' + 'a'.repeat(22)
  for (const [url, title, channel_id] of [
    ['https://youtu.be/0blocksrc01', 'Block by ID', ' ' + id + ' '],
    ['https://youtu.be/0blocksrc02', 'Namesake', id.slice(0, -1) + 'A'],
    ['https://youtu.be/0blocksrc03', 'Unknown ID', ''],
    ['https://nas/media', 'Local link', null],
    ['https://www.blocksite.example/test', 'Site test', null],
  ]) {
    const added = await request.post('/items', {
      headers,
      data: { urls: [url], title, rating: 'like' },
    })
    expect(added.ok()).toBeTruthy()
    if (channel_id !== null) {
      const [item] = await added.json()
      const result = await request.put('/items/' + item.id + '/details', {
        headers,
        data: { title, corrections: { channel: 'Same name', channel_id } },
      })
      expect(result.ok()).toBeTruthy()
    }
  }
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const card = (title) =>
    page.locator('article').filter({ has: page.getByText(title, { exact: true }) })
  const video = card('Block by ID'),
    site = card('Site test'),
    unknown = card('Unknown ID')
  const local = card('Local link')
  await local.locator('summary').filter({ hasText: 'Metadata' }).click()
  await expect(local.getByText(/Site blocking requires/)).toBeVisible()
  await expect(local.getByRole('button', { name: 'Block site' })).toHaveCount(0)
  await unknown.locator('summary').filter({ hasText: 'Metadata' }).click()
  await expect(unknown.getByText(/Channel ID unavailable/)).toBeVisible()
  await expect(unknown.getByRole('button', { name: 'Block channel' })).toHaveCount(0)
  await video.locator('summary').filter({ hasText: 'Metadata' }).click()
  page.once('dialog', (d) => d.accept())
  await video.getByRole('button', { name: 'Block channel' }).click()
  await expect(video.getByText('Excluded channel')).toBeVisible()
  await expect(card('Namesake').getByText('Excluded channel')).toHaveCount(0)
  await site.locator('summary').filter({ hasText: 'Metadata' }).click()
  page.once('dialog', (d) => d.accept())
  await site.getByRole('button', { name: 'Block site' }).click()
  await expect(site.getByText('Excluded site')).toBeVisible()
  await page.getByText('Preferences', { exact: true }).click()
  const remove = async (value) => {
    const row = page.locator('div.actions').filter({ hasText: value })
    await row.getByRole('button', { name: 'Remove rule' }).click()
    await expect(row).toHaveCount(0)
  }
  await remove('exclude · channel ID · ' + id)
  await remove('exclude · site · blocksite.example')
  await expect(video.getByText('Excluded channel')).toHaveCount(0)
  await expect(site.getByText('Excluded site')).toHaveCount(0)
  const types = page.getByRole('group', { name: 'Rule type' })
  await types.getByRole('button', { name: 'Channel ID' }).click()
  const field = page.getByLabel('YouTube channel ID', { exact: true })
  await field.fill('Same name')
  expect(await field.evaluate((input) => input.validity.patternMismatch)).toBe(true)
  await field.fill(id)
  await page.getByText('Save rule').click()
  await expect(video.getByText('Excluded channel')).toBeVisible()
  await remove('exclude · channel ID · ' + id)
  await types.getByRole('button', { name: 'Site' }).click()
  await page.getByLabel('Domain or website URL').fill('https://blocksite.example/more')
  await page.getByText('Save rule').click()
  await expect(site.getByText('Excluded site')).toBeVisible()
  await remove('exclude · site · blocksite.example')
})
