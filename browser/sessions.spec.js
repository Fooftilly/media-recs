import { test, expect } from '@playwright/test'

test('browse recent sessions, reopen a batch and clear its filter', async ({ page, request }) => {
  const sessions = Array.from({ length: 11 }, (_, i) => ({
    id: i + 1,
    brief: 'Session labs ' + i,
    mode: 'deep_dive',
    created: '2026-12-12 12:00:00',
    signals: 'Practical examples',
  }))
  const items = sessions.map(({ id }) => ({
    source: 'agent',
    session_id: id,
    title: 'Session video ' + id,
    url: 'https://youtu.be/batch' + String(id).padStart(6, '0'),
  }))
  const imported = await request.post('/import', {
    headers: { Authorization: 'Bearer test-owner' },
    data: {
      format: 'json',
      text: JSON.stringify({ version: 'yt-recs/1', groups: [], rules: [], items, sessions }),
    },
  })
  expect(imported.ok()).toBeTruthy()
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByRole('searchbox').fill('no result here')
  await page.getByRole('button', { name: 'Sessions', exact: true }).click()
  await expect(page.getByText('Session labs 10', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Older sessions' }).click()
  const batch = page.locator('section').filter({ hasText: 'Session labs 0' })
  await expect(batch.getByText('Practical examples')).toBeVisible()
  await batch.getByRole('button', { name: /View picks/ }).click()
  await expect(page.locator('article')).toHaveCount(1)
  await expect(page.locator('article')).toContainText('Session video 1')
  await page.getByRole('button', { name: 'Clear session filter' }).click()
  await expect(page.locator('article').filter({ hasText: 'Session video 11' })).toBeVisible()
})
