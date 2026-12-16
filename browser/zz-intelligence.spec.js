import { test, expect } from '@playwright/test'
test('review patterns, manage a local index and change batch limits', async ({ page, request }) => {
  const add = async (id) => {
    const response = await request.post('/items', {
      headers: { Authorization: 'Bearer test-owner' },
      data: {
        urls: ['https://example.org/index/' + id],
        title: 'Bridge lesson ' + id,
        rating: 'like',
      },
    })
    expect(response.ok()).toBeTruthy()
  }
  await add(1)
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  await button('Discovery').click()
  await expect(page.getByText(/Feedback on \d+ items/)).toBeVisible()
  await button('Similarity').click()
  await button('Build local index').click()
  const ready = page.getByText(/^Ready ·/)
  await expect(ready).toBeVisible()
  const initial = Number((await ready.textContent()).match(/(\d+) indexed/)[1])
  await expect(button('Rebuild')).toBeEnabled()
  await add(2)
  await page.reload()
  await button('Discovery').click()
  await button('Similarity').click()
  await expect(ready).toContainText('Ready · ' + (initial + 1) + ' indexed')
  const scheduled = page.waitForResponse(
    (res) => res.url().endsWith('/similarity?background=true') && res.request().method() === 'POST',
  )
  await button('Rebuild').click()
  expect((await scheduled).ok()).toBeTruthy()
  await expect(ready).toBeVisible()
  await button('Disable and erase index').click()
  await expect(button('Build local index')).toBeVisible()
  await button('Limits').click()
  await page.getByLabel('Per channel', { exact: true }).fill('2')
  await button('Save limits').click()
  await expect(page.getByText('Recommendation controls saved')).toBeVisible()
  await page.reload()
  await button('Discovery').click()
  await button('Limits').click()
  await expect(page.getByLabel('Per channel', { exact: true })).toHaveValue('2')
})
