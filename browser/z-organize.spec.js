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

test('keyboard controls move queued items across pages in both directions', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const urls = Array.from({ length: 11 }, (_, i) => 'https://example.org/queue-boundary/' + i)
  const added = await request.post('/items', { headers, data: { urls, rating: 'neutral' } })
  expect(added.ok()).toBeTruthy()
  for (const { id } of await added.json()) {
    expect(
      (await request.post('/later/' + id, { headers, data: { action: 'add' } })).ok(),
    ).toBeTruthy()
  }
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  await page.getByRole('navigation', { name: 'Shortcuts' }).getByText('Save for later').click()
  await button('Pages').click()
  await button('10').click()
  await expect(page.locator('article')).toHaveCount(10)
  const last = page.locator('article').last()
  const url = await last.locator('a.title').getAttribute('href')
  const moved = page.locator('article').filter({ has: page.locator('a.title[href="' + url + '"]') })
  const down = moved.getByRole('button', { name: 'Down', exact: true })
  await expect(down).toBeEnabled()
  await down.press('Enter')
  await expect(moved).toHaveCount(0)
  const pager = page.getByRole('navigation', { name: 'Pagination' })
  await pager.getByRole('button', { name: 'Next' }).click()
  const up = moved.getByRole('button', { name: 'Up', exact: true })
  await expect(up).toBeEnabled()
  await up.press('Enter')
  await expect(moved).toHaveCount(0)
  await pager.getByRole('button', { name: 'Previous' }).click()
  await expect(last.locator('a.title')).toHaveAttribute('href', url)
})
