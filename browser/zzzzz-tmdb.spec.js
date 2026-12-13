import { test, expect } from '@playwright/test'

test('localized TMDB lookup, credits, artwork, episode titles and progress on mobile', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 360, height: 780 })
  const headers = { Authorization: 'Bearer test-owner' }
  const automatic = (await (await request.get('/library', { headers })).json()).settings.automatic
  const setAutomatic = async (value) =>
    expect(
      (await request.patch('/settings', { headers, data: { automatic: value } })).ok(),
    ).toBeTruthy()
  const match = {
    provider: 'TMDB',
    tmdb_type: 'tv',
    source_id: '9711',
    title: 'Northern Stars',
    locale: 'sr-RS',
    year: 2024,
    poster_path: '/stars.jpg',
  }
  const calls = []
  const mock = (name, json) =>
    page.route('**/screen/' + name, (route) => {
      calls.push(route.request().postDataJSON())
      return route.fulfill({ json })
    })
  await page.route('**/screen/providers', (route) => route.fulfill({ json: { tmdb: true } }))
  await mock('search', [match])
  await mock('tmdb', {
    ...match,
    created_by: 'A. Writer',
    cast: 'B. Star',
    production_companies: 'Northern Films',
    seasons: [{ number: 1, count: 2, name: 'First' }],
    wikidata_id: 'Q817',
    imdb_id: 'tt1234567',
  })
  await mock('wikidata', { cast: 'Other', country: 'France' })
  await mock('episodes', [
    { number: 1, name: 'Frozen Moon' },
    { number: 2, name: 'Sunrise' },
  ])
  await page.route('**/items/*/thumbnail', (route) =>
    route.fulfill({ contentType: 'image/jpeg', body: 'fixture' }),
  )
  try {
    await setAutomatic(true)
    await page.goto('/#/media/tv_show')
    await page.locator('input[type=password]').fill('test-owner')
    await page.getByText('Open library').click()
    await page.locator('header').getByText('Add media').click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Metadata locale').fill('sr-RS')
    await dialog.getByLabel('Search title').fill('tt1234567')
    await dialog.getByRole('button', { name: 'Search TMDB' }).click()
    await dialog.getByText('Use Northern Stars 2024').click()
    await expect(dialog.getByLabel('Creator')).toHaveValue('A. Writer')
    await dialog.getByText('Fill gaps from Wikidata').click()
    await expect(dialog.locator('.screen-details')).toContainText('France')
    await expect(dialog.locator('.screen-details')).toContainText('B. Star')
    await dialog.getByText('Save work').click()
    const card = page.locator('article').filter({ hasText: 'Northern Stars' })
    await expect(card.locator('img.poster')).toHaveAttribute('src', /^blob:/)
    await card.locator('.metadata summary').first().click()
    await expect(card.getByRole('link', { name: 'IMDb' })).toHaveAttribute(
      'href',
      'https://www.imdb.com/title/tt1234567/',
    )
    await card.locator('.episodes summary').click()
    await card.getByText('Load episode titles from TMDB').click()
    await card.getByText('Episode 2 Sunrise').click()
    await expect(card.locator('.episodes summary')).toHaveText('Episodes · 1 watched')
    await expect(card.getByRole('button', { name: 'In progress' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(calls).toEqual([
      { title: 'tt1234567', media_type: 'tv_show', provider: 'TMDB', locale: 'sr-RS' },
      { tmdb_type: 'tv', source_id: '9711', locale: 'sr-RS' },
      { wikidata_id: 'Q817' },
      { tmdb_type: 'tv', source_id: '9711', season: 1, locale: 'sr-RS' },
    ])
    await setAutomatic(false)
    await page.reload()
    await card.locator('.episodes summary').click()
    await expect(card.locator('img.poster')).toHaveCount(0)
    const episode = card.getByRole('button', { name: /Episode 2/ })
    await expect(episode).toHaveAttribute('aria-pressed', 'true')
    await episode.click()
    await expect(card.locator('.episodes summary')).toHaveText('Episodes · 0 watched')
    const seasons = card.locator('.episodes select')
    await expect(seasons.locator('option')).toHaveText(['Specials', 'First'])
    await seasons.selectOption('0')
    await card.getByRole('button', { name: 'Mark watched', exact: true }).click()
    await expect(card.locator('.episodes summary')).toHaveText('Episodes · 1 watched')
    await seasons.selectOption('1')
    await expect(episode).toHaveAttribute('aria-pressed', 'false')
    await seasons.selectOption('0')
    await expect(card.getByRole('button', { name: /Episode 1/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  } finally {
    await setAutomatic(automatic)
  }
})
