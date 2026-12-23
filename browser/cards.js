import { expect } from '@playwright/test'

// Less common card actions sit in one menu. Leave it open when an earlier step opened it.
export async function openActions(card) {
  const menu = card.locator('details.more')
  if (!(await menu.evaluate((element) => element.open)))
    await menu.getByText('More actions', { exact: true }).click()
}

// A media type without items sits under More types, so its place depends on earlier tests.
export async function openMediaPage(page, name) {
  const pages = page.getByRole('navigation', { name: 'Media pages' })
  const link = pages.getByRole('link', { name, exact: true })
  await expect(pages.locator('a').filter({ hasText: name })).not.toHaveCount(0)
  if (!(await link.isVisible())) await pages.getByText('More types', { exact: true }).click()
  await link.click()
}
