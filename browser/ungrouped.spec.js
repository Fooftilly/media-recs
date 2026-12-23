import { expect, test } from '@playwright/test'
import { openActions } from './cards'

test('Ungrouped follows memberships across scroll batches and link edits', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const urls = Array.from({ length: 26 }, (_, i) => 'https://example.org/loose-links/' + i)
  const group = await request.post('/groups', { headers, data: { name: 'Filed links' } })
  expect(group.ok()).toBe(true)
  const saved = await request.post('/items', { headers, data: { urls, rating: 'like' } })
  expect(saved.ok()).toBe(true)
  const filed = await request.post('/items', {
    headers,
    data: {
      urls: ['https://example.org/loose-links/filed'],
      group_id: (await group.json()).id,
      rating: 'like',
    },
  })
  expect(filed.ok()).toBe(true)
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  const search = page.getByLabel('Search', { exact: true })
  await search.fill('/loose-links/')
  await expect(page.getByText('1–24 of 27', { exact: true })).toBeVisible()
  await button('Ungrouped').click()
  await expect(page.getByText('1–24 of 26', { exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'All media / Ungrouped' })).toBeVisible()
  await expect(button('Delete group')).toHaveCount(0)
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
  await expect(page.getByText('1–26 of 26', { exact: true })).toBeVisible()
  await expect(page.getByText(/loose-links\/filed/)).toHaveCount(0)
  const card = page.locator('article').filter({ hasText: urls[25] })
  await openActions(card)
  await card.getByText('Groups (0)').click()
  await card.getByLabel('Filed links').click()
  await expect(card).toHaveCount(0)
  await expect(button('Ungrouped')).toHaveAttribute('aria-pressed', 'true')
  await button('Filed links').click()
  await expect(card).toHaveCount(1)
  await openActions(card)
  await card.getByText('Groups (1)').click()
  await card.getByLabel('Filed links').click()
  await expect(card).toHaveCount(0)
  await button('Ungrouped').click()
  await expect(card).toHaveCount(1)
  await button('Add media').click()
  await page.locator('dialog textarea').fill('https://example.org/loose-links/new')
  await button('Save links').click()
  await expect(
    page.getByRole('link', { name: 'https://example.org/loose-links/new', exact: true }),
  ).toBeVisible()
  await expect(button('Ungrouped')).toHaveAttribute('aria-pressed', 'true')
  await button('All topics').click()
  await expect(
    page.getByRole('link', { name: 'https://example.org/loose-links/filed', exact: true }),
  ).toBeVisible()
})
