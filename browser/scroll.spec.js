import { test, expect } from '@playwright/test'

async function setup(page, request, prefix, count) {
  const urls = Array.from({ length: count }, (_, i) => 'https://example.org/' + prefix + '/' + i)
  const response = await request.post('/items', {
    headers: { Authorization: 'Bearer test-owner' },
    data: { urls, rating: 'like' },
  })
  expect(response.ok()).toBe(true)
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByLabel('Search', { exact: true }).fill('/' + prefix + '/')
  await expect(page.getByText('1–24 of ' + count, { exact: true })).toBeVisible()
  return urls.reverse()
}

async function bottom(page) {
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
}
test('scroll both ways with bounded cards, preserved position and selection', async ({
  page,
  request,
}) => {
  const urls = await setup(page, request, 'long-feed', 145)
  const cards = page.locator('article')
  const entries = () =>
    cards.locator('a.source').evaluateAll((links) => links.map((link) => link.href))
  await cards.first().getByRole('checkbox').check()
  await page.getByLabel('Minimize actions').click()
  for (const end of [48, 72, 96, 120, 144, 145]) {
    const start = Math.max(0, Math.ceil(end / 24) * 24 - 72)
    const before = await cards.last().locator('a.title').getAttribute('href')
    const anchor = await page.evaluate(() => {
      window.scrollTo(0, document.documentElement.scrollHeight)
      return Array.from(document.querySelectorAll('article a.title')).at(-1).getBoundingClientRect()
        .top
    })
    await expect(page.getByText(start + 1 + '–' + end + ' of 145', { exact: true })).toBeVisible()
    expect(await entries()).toEqual(urls.slice(start, end))
    if (end >= 96) {
      const top = await page
        .locator('article a.title[href="' + before + '"]')
        .evaluate((el) => el.getBoundingClientRect().top)
      expect(Math.abs(top - anchor)).toBeLessThan(3)
    }
  }
  await expect(page.getByText('End of results')).toBeVisible()
  await expect(page.getByText('1 outside view')).toBeVisible()
  for (const start of [72, 48, 24, 0]) {
    await page.evaluate(() => window.scrollTo(0, 0))
    await expect(
      page.getByText(start + 1 + '–' + (start + 72) + ' of 145', { exact: true }),
    ).toBeVisible()
    expect(await entries()).toEqual(urls.slice(start, start + 72))
  }
  await expect(cards.first().getByRole('checkbox')).toBeChecked()
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(cards).toHaveCount(72)
  await page.getByLabel('View options').click()
  await page.getByRole('button', { name: 'Pages', exact: true }).click()
  await expect(cards).toHaveCount(25)
  await page.reload()
  await page.getByLabel('View options').click()
  await expect(page.getByRole('button', { name: 'Pages', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})
test('a failed batch can retry and a delayed batch cannot replace a new search', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 780 })
  await setup(page, request, 'test-scroll-retry', 80)
  await page.getByLabel('List view').click()
  const started = Promise.withResolvers(),
    release = Promise.withResolvers()
  let attempts = 0
  await page.route('**/page?*', async (route) => {
    const { searchParams } = new URL(route.request().url())
    if (searchParams.get('page') === '2' && ++attempts === 1)
      return route.fulfill({ status: 503, json: { detail: 'Read failed' } })
    if (searchParams.get('page') === '3') {
      const response = await route.fetch()
      started.resolve()
      await release.promise
      return route.fulfill({ response })
    }
    await route.continue()
  })
  await bottom(page)
  await expect(page.getByRole('alert')).toHaveText('Read failed')
  await expect(page.locator('article')).toHaveCount(24)
  await page.getByText('Retry', { exact: true }).click()
  await expect(page.locator('article')).toHaveCount(48)
  expect(attempts).toBe(2)
  await bottom(page)
  await started.promise
  try {
    await page.getByLabel('Search', { exact: true }).fill('/test-scroll-retry/79')
    await expect(page.locator('article')).toHaveCount(1)
  } finally {
    release.resolve()
  }
  await expect(page.locator('article a.title')).toContainText('test-scroll-retry/79')
  await expect(page.getByText('Load more', { exact: true })).toHaveCount(0)
})

test('a concurrent insert rebuilds the target window without skipping or duplicating a link', async ({
  page,
  request,
}) => {
  const urls = await setup(page, request, 'scroll-reorder', 75)
  const link = 'https://example.org/scroll-reorder/extra'
  const add = await request.post('/items', {
    headers: { Authorization: 'Bearer test-owner' },
    data: { urls: [link], rating: 'neutral' },
  })
  expect(add.ok()).toBe(true)
  await bottom(page)
  await expect(page.getByText('1–48 of 76', { exact: true })).toBeVisible()
  const actual = await page
    .locator('article a.source')
    .evaluateAll((links) => links.map((link) => link.href))
  expect(actual).toEqual([link, ...urls.slice(0, 47)])
})

test('reversing direction while a batch loads keeps the current cards', async ({
  page,
  request,
}) => {
  const urls = await setup(page, request, 'scroll-reverse', 120)
  for (const end of [48, 72]) {
    await bottom(page)
    await expect(page.locator('article')).toHaveCount(end)
  }
  const started = Promise.withResolvers(),
    release = Promise.withResolvers()
  await page.route('**/page?*', async (route) => {
    const response = await route.fetch()
    started.resolve()
    await release.promise
    await route.fulfill({ response })
  })
  await bottom(page)
  await started.promise
  await page.evaluate(() => window.scrollTo(0, 0))
  release.resolve()
  await expect(page.getByRole('button', { name: 'Load more' })).toBeEnabled()
  await expect(page.locator('article a.source').first()).toHaveAttribute('href', urls[0])
  await expect(page.getByText('1–72 of 120', { exact: true })).toBeVisible()
})
