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
  await expect(page.getByText(/Feedback on \d+ links/)).toBeVisible()
  await button('Similarity').click()
  await button('Build local index').click()
  await expect(button('Rebuild')).toBeVisible()
  await add(2)
  await page.reload()
  await button('Discovery').click()
  await button('Similarity').click()
  await expect(page.getByText('Library changed. Rebuild to find similar items.')).toBeVisible()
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
