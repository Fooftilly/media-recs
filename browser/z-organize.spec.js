import { test, expect } from '@playwright/test'
test('save a dynamic group and recover a queued link', async ({ page, request }) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const add = async (id) =>
    expect(
      (
        await request.post('/items', {
          headers,
          data: {
            urls: ['https://example.org/queue-demo/' + id],
            rating: 'like',
            tags: ['queue-demo'],
          },
        })
      ).ok(),
    ).toBeTruthy()
  await add(1)
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  await button('Filters').click()
  await page.getByLabel('Any tag', { exact: true }).fill('queue-demo,other-demo')
  await page.getByPlaceholder('Shortcut name').fill('Queue demo')
  await button('Save smart group').click()
  await expect(button('Queue demo')).toBeVisible()
  await button('Reset filters').click()
  await add(2)
  await button('Queue demo').click()
  await expect(page.locator('article')).toHaveCount(2)
  const item = page.locator('article').filter({ hasText: 'queue-demo/2' })
  await item.getByRole('button', { name: 'Save for later', exact: true }).click()
  await page.getByRole('navigation', { name: 'Shortcuts' }).getByText('Save for later').click()
  await expect(page.locator('article')).toHaveCount(1)
  page.once('dialog', (d) => d.accept())
  await item.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(page.locator('article')).toHaveCount(0)
  await button('Organize').click()
  await button('Recycle bin').click()
  await button('Undo').first().click()
  await expect(item).toBeVisible()
})
