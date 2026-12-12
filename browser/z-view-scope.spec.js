import { expect, test } from '@playwright/test'

test('a deleted group keeps its saved view scoped across tabs and undo', async ({
  page,
  request,
  context,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const create = async (path, data) => {
    const result = await request.post(path, { headers, data })
    expect(result.ok()).toBeTruthy()
    return result.json()
  }
  const { id } = await create('/groups', { name: 'Scoped topic' })
  const tag = 'test-view-scope'
  for (const group_id of [id, null]) {
    await create('/items', {
      urls: ['https://example.org/scoped/' + group_id],
      tags: [tag],
      group_id,
      rating: 'like',
    })
  }
  await create('/views', {
    name: 'Scoped shortcut',
    kind: 'smart',
    spec: { group_id: id, tags_all: tag },
  })
  const other = await context.newPage()
  const button = (tab, name) => tab.getByRole('button', { name, exact: true })
  const tabs = [page, other]
  for (const tab of tabs) {
    await tab.goto('/')
    await tab.locator('input[type=password]').fill('test-owner')
    await tab.getByText('Open library').click()
    await button(tab, 'Scoped shortcut').click()
    await expect(tab.locator('article')).toHaveCount(1)
  }
  async function remove() {
    page.once('dialog', (dialog) => dialog.accept())
    await button(page, 'Delete group').click()
  }
  await remove()
  for (const tab of tabs) {
    await expect(tab.locator('h1')).toContainText('Deleted group')
    await expect(tab.locator('article')).toHaveCount(0)
    await expect(button(tab, 'All topics')).toHaveAttribute('aria-pressed', 'false')
  }
  await button(page, 'Organize').click()
  await button(page, 'Recycle bin').click()
  await button(page, 'Undo').first().click()
  for (const tab of tabs) {
    await expect(tab.locator('h1')).toContainText('Scoped topic')
    await expect(tab.locator('article')).toHaveCount(1)
  }
  // A manual change leaves the saved view. Ordinary navigation still falls back.
  await button(page, 'All topics').click()
  await expect(page.locator('article')).toHaveCount(2)
  await button(page, 'Scoped topic').click()
  await expect(page.locator('article')).toHaveCount(1)
  await remove()
  await expect(button(page, 'All topics')).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('article')).toHaveCount(2)
  await expect(other.locator('article')).toHaveCount(0)
})
