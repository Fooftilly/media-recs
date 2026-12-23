import { test, expect } from '@playwright/test'
import { openActions } from './cards'
test('reuse matching tags from single, new and bulk link editors', async ({ page, request }) => {
  const headers = { Authorization: 'Bearer test-owner' }
  for (const [i, tags] of [
    ['source', ['Fiber optics', 'Firewalls', 'Lab notes']],
    ['target', ['Firewalls']],
  ]) {
    expect(
      (
        await request.post('/items', {
          headers,
          data: { urls: ['https://example.org/tagging/' + i], rating: 'like', tags },
        })
      ).ok(),
    ).toBeTruthy()
  }
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const item = page.locator('article').filter({ hasText: 'tagging/target' })
  const field = page.getByPlaceholder('Networking, tutorials')
  const option = (name) => page.getByRole('option', { name, exact: true })
  await openActions(item)
  await item.getByRole('button', { name: 'Add tags' }).click()
  await field.fill('New tag, FI')
  await expect(option('Firewalls')).toHaveCount(0)
  await expect(option('Fiber optics')).toBeVisible()
  await field.press('ArrowDown')
  await field.press('Enter')
  await expect(field).toHaveValue('New tag, Fiber optics, ')
  await field.pressSequentially('notes')
  await option('Lab notes').click()
  await page.getByRole('button', { name: 'Save tags' }).click()
  for (const name of ['New tag', 'Fiber optics', 'Lab notes'])
    await expect(item.getByLabel('Remove tag ' + name)).toBeVisible()
  await page.locator('header').getByRole('button', { name: 'Add media' }).click()
  await field.fill('Lab notes, Lab')
  await expect(option('Lab notes')).toHaveCount(0)
  await field.fill('fiber')
  await option('Fiber optics').click()
  await expect(field).toHaveValue('Fiber optics, ')
  page.once('dialog', (d) => d.accept())
  await page.getByRole('dialog').getByText('Cancel').click()
  await page.setViewportSize({ width: 390, height: 845 })
  await item.locator('input[type=checkbox]').first().check()
  await page.getByRole('group', { name: 'Bulk action' }).getByText('Tag', { exact: true }).click()
  const bulk = page.getByLabel('Tags for selected links')
  await bulk.fill('new, optic')
  await option('Fiber optics').click()
  await expect(bulk).toHaveValue('new, Fiber optics, ')
})
