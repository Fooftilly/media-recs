import { test, expect } from '@playwright/test'
import { openActions, openMediaPage } from './cards'

test('log a book without a URL, edit, filter reading and mark it read on mobile', async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 780 })
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.locator('header').getByText('Add media').click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Title or topic').fill('The Great Grid')
  await dialog.locator('.media-picker summary').click()
  await dialog.getByRole('button', { name: 'Book', exact: true }).click()
  await dialog.getByLabel('Creator').fill('Jo North')
  await dialog.getByLabel('Year').fill('2005')
  await expect(dialog.getByRole('button', { name: 'Unrated', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await dialog.getByText('Save work').click()
  const card = page.locator('article').filter({ hasText: 'The Great Grid' })
  await expect(card).toContainText('Book · Jo North · 2005')
  await expect(card.locator('a.source')).toHaveCount(0)
  await expect(card.locator('a.title')).toHaveAttribute('href', /^#\/item\/\d+$/)
  await expect(
    card.getByRole('group', { name: 'Rating' }).locator('[aria-pressed="true"]'),
  ).toHaveCount(0)
  const read = card.getByRole('button', { name: 'Read', exact: true })
  await read.click()
  await expect(read).toHaveAttribute('aria-pressed', 'true')
  await openActions(card)
  await card.getByRole('button', { name: 'Edit details' }).click()
  await dialog.getByLabel('Creator').fill('Jo West')
  await dialog.getByText('Save details').click()
  await expect(card).toContainText('Jo West')
  const picker = page.locator('.media-filter')
  await picker.locator('summary').click()
  await picker.getByRole('button', { name: 'Music', exact: true }).click()
  await expect(card).toHaveCount(0)
  await picker.locator('summary').click()
  await picker.getByRole('button', { name: 'All reading' }).click()
  await expect(card).toBeVisible()
  await expect(read).toHaveAttribute('aria-pressed', 'true')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('bookmark a media page, preview a TV match and resume an in-progress series', async ({
  page,
}) => {
  const searches = []
  await page.route('**/screen/search', (route) => {
    searches.push(route.request().postDataJSON())
    return route.fulfill({
      json: [
        {
          provider: 'TVmaze',
          source_id: '22',
          title: 'Grid Signals',
          network: 'Telecast',
          year: 2020,
          genres: 'Drama',
          series_status: 'Running',
          runtime_minutes: 52,
        },
      ],
    })
  })
  await page.goto('/#/media/tv_show')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await expect(page.locator('h1')).toHaveText('TV shows')
  await page.locator('header').getByText('Add media').click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Title or topic').fill('Grid Signals')
  await dialog.getByLabel('Creator').fill('Owner credit')
  expect(searches).toEqual([])
  await dialog.getByRole('button', { name: 'Search TVmaze' }).click()
  await dialog.getByRole('button', { name: 'Use Grid Signals 2020' }).click()
  expect(searches).toEqual([{ media_type: 'tv_show', title: 'Grid Signals' }])
  await expect(dialog.getByLabel('Creator')).toHaveValue('Owner credit')
  await dialog.getByText('Save work').click()
  const card = page.locator('article').filter({ hasText: 'Grid Signals' })
  await expect(card).toContainText('TV show · Owner credit · 2020')
  await openActions(card)
  await card.locator('details.metadata > summary').click()
  await expect(card.locator('.screen-details')).toContainText('Telecast')
  await expect(card.getByRole('link', { name: 'TVmaze' })).toHaveAttribute(
    'href',
    'https://www.tvmaze.com/shows/22',
  )
  await card.getByRole('button', { name: 'In progress' }).click()
  await expect(card.getByRole('button', { name: 'In progress' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await openMediaPage(page, 'Films')
  await expect(page).toHaveURL(/#\/media\/film$/)
  await expect(card).toHaveCount(0)
  await page.goBack()
  await expect(card).toBeVisible()
  await page.reload()
  await expect(page.locator('h1')).toHaveText('TV shows')
  await page.getByRole('navigation', { name: 'Continue' }).getByText('In progress').click()
  await expect(card.getByRole('button', { name: 'In progress' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await openActions(card)
  await card.getByRole('button', { name: 'Edit details' }).click()
  await expect(dialog.getByText('Channel ID')).toHaveCount(0)
  await expect(dialog.getByLabel('Publisher ID')).toHaveCount(0)
  for (const label of ['Metadata title', 'Author', 'Published']) {
    await expect(dialog.getByLabel(label, { exact: true })).toHaveCount(0)
  }
  await expect(dialog.getByText('Remove match')).toBeVisible()
  await expect(dialog.getByText('Runtime (seconds)')).toBeHidden()
  await dialog.getByText('Manual details').click()
  await expect(dialog.getByText('Runtime (seconds)')).toBeVisible()
  await dialog.getByText('Cancel').click()
  await card.getByRole('button', { name: 'Watched', exact: true }).click()
  await expect(card).toHaveCount(0)
  expect(searches).toHaveLength(1)
})

test('a film keeps its own credits and runtime when linked to a YouTube video', async ({
  page,
}) => {
  await page.route('**/screen/search', (route) =>
    route.fulfill({
      json: [
        {
          provider: 'Wikidata',
          source_id: 'Q101',
          title: 'Long Lines',
          year: 1995,
          director: 'Jo East',
          runtime_minutes: 95,
        },
        {
          provider: 'Wikidata',
          source_id: 'Q102',
          title: 'Long Lines',
          year: 2022,
          director: 'Jo West',
          runtime_minutes: 116,
          language: 'Modern Greek, English',
          language_codes: ['el', 'en'],
        },
      ],
    }),
  )
  await page.goto('/#/media/film')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.locator('header').getByText('Add media').click()
  const dialog = page.getByRole('dialog')
  await dialog.getByPlaceholder('https://…').fill('https://youtu.be/filmclip123')
  await dialog.getByLabel('Search title').fill('Long Lines')
  await dialog.getByText('Search Wikidata').click()
  await dialog.getByText('Use Long Lines 1995').click()
  await expect(dialog.getByLabel('Year')).toHaveValue('1995')
  await dialog.getByText('Search Wikidata').click()
  await dialog.getByText('Use Long Lines 2022').click()
  await expect(dialog.getByLabel('Year')).toHaveValue('2022')
  await dialog.getByText('Save links').click()
  const card = page.locator('article').filter({ hasText: 'Long Lines' })
  await expect(card.locator('.byline')).toHaveText('Film · Jo West · 2022')
  await expect(card.locator('.stamp')).toContainText('116 min')
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  const language = page.getByLabel('Language code', { exact: true })
  await language.fill('grc')
  await expect(page.getByText('No matching items')).toBeVisible()
  await language.fill('el')
  await expect(card).toBeVisible()
  await openActions(card)
  await card.locator('details.metadata > summary').click()
  await expect(card.locator('.screen-details')).toContainText('Modern Greek, English')
  await language.clear()
  await page.getByRole('button', { name: 'Close panel' }).click()
  await openActions(card)
  await card.getByRole('button', { name: 'Edit details' }).click()
  await expect(dialog.getByText('Search Wikidata')).toBeVisible()
  await expect(dialog.getByText('YouTube metadata')).toBeHidden()
  await dialog.getByText('Linked source details').click()
  await expect(dialog.getByText('YouTube metadata')).toBeVisible()
  await dialog.getByText('Remove match').click()
  await dialog.getByText('Save details').click()
  await expect(card.locator('.stamp')).toHaveText('Film')
  await expect(card.locator('.byline')).toHaveText('Film · Jo West · 2022')
  await openActions(card)
  await card.getByRole('button', { name: 'Edit details' }).click()
  await dialog.getByLabel('Creator').clear()
  await dialog.getByText('Linked source details').click()
  await dialog.getByLabel('Uploader', { exact: true }).fill('Trailer uploader')
  await dialog.getByText('Save details').click()
  await expect(card.locator('.byline')).toHaveText('Film · 2022')
})

test('resetting web publisher corrections restores the creator and clears an exclusion', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const item = {
    url: 'https://example.org/publisher-reset',
    title: 'Publisher reset article',
    media_type: 'article',
    metadata_status: 'ready',
    metadata: { channel: 'Original Press', channel_id: 'press-123' },
    corrections: {
      channel: 'Incorrect Press',
      channel_id: 'press-456',
      description: 'Keep this edit',
    },
  }
  const imported = await request.post('/import', {
    headers,
    data: {
      mode: 'merge',
      format: 'json',
      text: JSON.stringify({ version: 'yt-recs/1', groups: [], rules: [], items: [item] }),
    },
  })
  expect(imported.ok()).toBeTruthy()
  const rule = await request.post('/rules', {
    headers,
    data: { kind: 'channel', value: item.corrections.channel },
  })
  expect(rule.ok()).toBeTruthy()
  const publishers = async () =>
    (await request.get('/organize?kind=channels&q=Press', { headers })).json()
  expect(await publishers()).toContainEqual(
    expect.objectContaining({ creator: 'name:incorrect press' }),
  )
  await page.goto('/#/media/article')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const card = page.locator('article').filter({ hasText: item.title })
  await expect(card.getByText('Excluded channel')).toBeVisible()
  await openActions(card)
  await card.getByRole('button', { name: 'Edit details' }).click()
  const dialog = page.getByRole('dialog')
  for (const [label, field] of [
    ['Publisher', 'channel'],
    ['Publisher ID', 'channel_id'],
  ]) {
    const input = dialog.getByLabel(label, { exact: true })
    await expect(input).toHaveValue(item.corrections[field])
    await dialog.getByRole('button', { name: 'Reset ' + label + ' to source' }).click()
    await expect(input).toHaveValue(item.metadata[field])
  }
  await dialog.getByText('Save details').click()
  await expect(card.locator('.byline')).toContainText(item.metadata.channel)
  await expect(card.getByText('Excluded channel')).toHaveCount(0)
  await openActions(card)
  await card.locator('details.metadata > summary').click()
  await expect(card.getByText('Publisher ID', { exact: true })).toBeVisible()
  await expect(card.getByText(item.metadata.channel_id, { exact: true })).toBeVisible()
  const updated = await publishers()
  expect(updated).toContainEqual(expect.objectContaining({ creator: 'name:original press' }))
  expect(updated).not.toContainEqual(expect.objectContaining({ creator: 'name:incorrect press' }))
  const { items } = await (await request.get('/page?query=publisher-reset', { headers })).json()
  expect(items.find((row) => row.url === item.url).corrections).toEqual({
    description: 'Keep this edit',
  })
})

test('clearing a film credit uses the matched director for the byline and exclusion', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const title = 'Summer Lights'
  const director = 'Rae North'
  const added = await request.post('/items', {
    headers,
    data: {
      urls: [],
      title,
      media_type: 'film',
      creator: 'Owner credit',
      rating: null,
      screen: { provider: 'Wikidata', source_id: 'Q103', title, director, year: 2016 },
    },
  })
  expect(added.ok()).toBeTruthy()
  const rule = await request.post('/rules', { headers, data: { kind: 'channel', value: director } })
  expect(rule.ok()).toBeTruthy()
  await page.goto('/#/media/film')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const card = page.locator('article').filter({ hasText: title })
  await expect(card.locator('.byline')).toHaveText('Film · Owner credit · 2016')
  await expect(card.getByText('Excluded channel')).toHaveCount(0)
  const edit = card.getByRole('button', { name: 'Edit details' })
  await openActions(card)
  await edit.click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Creator').clear()
  await dialog.getByText('Save details').click()
  await expect(card.locator('.byline')).toHaveText('Film · Rae North · 2016')
  await expect(card.getByText('Excluded channel')).toBeVisible()
  await openActions(card)
  await edit.click()
  await expect(dialog.getByLabel('Creator')).toHaveValue('')
  await dialog.getByText('Remove match').click()
  await dialog.getByText('Save details').click()
  await expect(card.locator('.byline')).toHaveText('Film')
  await expect(card.getByText('Excluded channel')).toHaveCount(0)
})

test('invalidating a match clears only its automatic fields across lookup remounts', async ({
  page,
}) => {
  const film = {
    provider: 'Wikidata',
    source_id: 'Q771',
    title: 'Winter Film',
    director: 'Film Director',
    year: 1995,
  }
  const show = {
    provider: 'TVmaze',
    source_id: '771',
    title: 'Winter Series',
    network: 'Telecast',
    year: 2022,
  }
  await page.route('**/screen/search', (route) =>
    route.fulfill({
      json: [route.request().postDataJSON().media_type === 'film' ? film : show],
    }),
  )
  await page.goto('/#/media/film')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.locator('header').getByText('Add media').click()
  const dialog = page.getByRole('dialog')
  const title = dialog.getByLabel('Title or topic')
  const creator = dialog.getByLabel('Creator')
  const year = dialog.getByLabel('Year')
  const links = dialog.getByPlaceholder('https://…')
  async function choose(match) {
    await dialog.getByLabel('Search title').fill('Winter')
    await dialog.getByText('Search ' + match.provider).click()
    await dialog.getByText('Use ' + match.title + ' ' + match.year).click()
  }
  await choose(film)
  await expect(creator).toHaveValue(film.director)
  await dialog.locator('.media-picker summary').click()
  await dialog.getByRole('button', { name: 'TV show', exact: true }).click()
  await choose(show)
  await expect(title).toHaveValue(show.title)
  await expect(creator).toHaveValue('')
  await expect(year).toHaveValue('2022')
  const single = 'https://example.org/winter'
  const multiple = single + '\nhttps://example.org/winter-2'
  await links.fill(single)
  await links.fill(multiple)
  await links.fill(single)
  await expect(title).toHaveValue('')
  await expect(year).toHaveValue('')
  await choose(show)
  await title.fill('My winter series')
  await creator.fill('My credit')
  await links.fill(multiple)
  await links.clear()
  await choose(show)
  await dialog.getByText('Save work').click()
  const card = page.locator('article').filter({ hasText: 'My winter series' })
  await page.getByRole('link', { name: 'TV shows', exact: true }).click()
  await expect(card.locator('.byline')).toHaveText('TV show · My credit · 2022')
})

test('resetting an archived author restores a title-only film to its learning path', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const title = 'Lighthouse Cartography'
  const otherEdits = {
    title: 'Alternate film title',
    published: '2005-02-01',
    description: 'Keep this text',
  }
  const item = {
    url: null,
    title,
    media_type: 'film',
    metadata: { author: 'Original credit' },
    corrections: { ...otherEdits, author: 'Wrong credit' },
  }
  const imported = await request.post('/import', {
    headers,
    data: {
      mode: 'merge',
      format: 'json',
      text: JSON.stringify({
        version: 'yt-recs/1',
        count: 1,
        groups: [],
        rules: [],
        items: [item],
      }),
    },
  })
  expect(imported.ok()).toBeTruthy()
  const rule = await request.post('/rules', {
    headers,
    data: { kind: 'channel', value: item.corrections.author },
  })
  expect(rule.ok()).toBeTruthy()
  const path = async () => (await request.get('/path?topic=cartography', { headers })).json()
  await page.goto('/#/media/film')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const card = page.locator('article').filter({ hasText: title })
  await expect(card.getByText('Excluded channel')).toBeVisible()
  await expect(card.locator('.byline')).toHaveText('Film · Wrong credit')
  expect(await path()).toEqual([])
  await openActions(card)
  await card.getByRole('button', { name: 'Edit details' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByText('Manual details').click()
  const author = dialog.getByLabel('Author', { exact: true })
  await expect(author).toHaveValue(item.corrections.author)
  await expect(dialog.getByLabel('Metadata title', { exact: true })).toHaveValue(otherEdits.title)
  await expect(dialog.getByLabel('Published', { exact: true })).toHaveValue(otherEdits.published)
  await dialog.getByRole('button', { name: 'Reset Author to source' }).click()
  await expect(author).toHaveValue(item.metadata.author)
  await dialog.getByText('Save details').click()
  await expect(dialog).toBeHidden()
  await expect(card.getByText('Excluded channel')).toHaveCount(0)
  await expect(card.locator('.byline')).toHaveText('Film · Original credit')
  expect(await path()).toEqual([expect.objectContaining({ title })])
  const { items } = await (await request.get('/page?query=cartography', { headers })).json()
  expect(items.find((row) => row.title === title)).toMatchObject({
    corrections: otherEdits,
    creator: '',
    media_type: 'film',
    url: null,
  })
})

test('shortcuts and Organize stay on the media page while saved views use their own scope', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  async function post(path, data) {
    const res = await request.post(path, { headers, data })
    expect(res.ok()).toBeTruthy()
    return res.json()
  }
  const tag = 'lunar-survey'
  const creator = 'Lunar Survey Studio'
  for (const [title, media_type] of [
    ['Lunar East', 'film'],
    ['Lunar book', 'book'],
    ['Lunar West', 'film'],
  ]) {
    const [{ id }] = await post('/items', {
      urls: [],
      title,
      media_type,
      creator,
      tags: [tag],
      rating: null,
    })
    await post('/later/' + id, { action: 'add' })
  }
  await post('/views', { name: 'All lunar titles', kind: 'smart', spec: { tags_all: tag } })
  await page.goto('/#/media/film')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  const shortcuts = page.getByRole('navigation', { name: 'Continue' })
  const later = shortcuts.getByText('Save for later')
  const titles = page.locator('article .title')
  await later.click()
  await expect(page).toHaveURL(/#\/media\/film$/)
  await expect(later.locator('b')).toHaveText('2')
  await expect(titles).toHaveText(['Lunar East', 'Lunar West'])
  await button('Down').first().click()
  await expect(titles).toHaveText(['Lunar West', 'Lunar East'])
  for (const blocked of [true, false]) {
    await button('Blocked videos').click()
    await expect(button('Blocked videos')).toHaveAttribute('aria-pressed', String(blocked))
    await expect(page).toHaveURL(/#\/media\/film$/)
  }
  await button('Organize').click()
  await page.getByRole('button', { name: /^Untagged ·/ }).click()
  await expect(button('Clear view')).toBeVisible()
  await expect(page).toHaveURL(/#\/media\/film$/)
  for (const [section, search, value, browse] of [
    ['Creators', 'Search channels', creator, 'Browse creator'],
    ['Tags', 'Search tags', tag, 'Browse tag'],
  ]) {
    await button('Organize').click()
    await button(section).click()
    await page.getByPlaceholder(search).fill(value)
    await page.getByRole('button', { name: new RegExp('^' + value) }).click()
    await button(browse).click()
    await expect(titles).toHaveText(['Lunar West', 'Lunar East'])
    await expect(page).toHaveURL(/#\/media\/film$/)
  }
  await button('All lunar titles').click()
  await expect(page).toHaveURL(/#\/media\/all$/)
  await expect(titles).toHaveText(['Lunar West', 'Lunar book', 'Lunar East'])
})

test('each health count opens the same number of results on Films and All reading', async ({
  page,
  request,
}) => {
  const items = ['film', 'film', 'book', 'article'].map((media_type, i) => ({
    url: 'https://example.org/health-scope/' + i,
    title: i < 2 ? 'Coastal Survey Film' : 'Coastal Survey Text',
    media_type,
    metadata_status: i % 2 ? 'unavailable' : 'manual',
  }))
  const imported = await request.post('/import', {
    headers: { Authorization: 'Bearer test-owner' },
    data: {
      mode: 'merge',
      format: 'json',
      text: JSON.stringify({ version: 'yt-recs/1', items, groups: [], rules: [] }),
    },
  })
  expect(imported.ok()).toBeTruthy()
  await page.goto('/#/media/film')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  for (const [type, heading] of [
    ['film', 'Films'],
    ['reading', 'All reading'],
  ]) {
    if (type === 'reading') await page.getByRole('link', { name: heading, exact: true }).click()
    await expect(page.locator('h1')).toHaveText(heading)
    for (const label of ['Missing metadata', 'Possible duplicates', 'Untagged', 'Unavailable']) {
      await page.getByRole('button', { name: 'Organize', exact: true }).click()
      const button = page.getByRole('button', { name: new RegExp('^' + label + ' · ') })
      const count = Number((await button.innerText()).split('·')[1])
      expect(count).toBeGreaterThan(0)
      await button.click()
      await expect(page.locator('.position [role=status]')).toHaveText(
        new RegExp(' of ' + count + '$'),
      )
      await expect(page).toHaveURL(new RegExp('#/media/' + type + '$'))
    }
  }
})

test('media switches preserve active filters', async ({ page, request }) => {
  const headers = { Authorization: 'Bearer test-owner' }
  async function post(path, data) {
    const res = await request.post(path, { headers, data })
    expect(res.ok()).toBeTruthy()
    return res.json()
  }
  const name = 'Filter persistence group'
  const tag = 'persistent-filter'
  const query = 'Persistent Grid'
  const group = await post('/groups', { name })
  for (const [media_type, title, urls] of [
    ['video', query + ' Video', ['https://youtu.be/Persist0001']],
    ['book', query + ' Book', []],
  ]) {
    const [{ id }] = await post('/items', {
      urls,
      title,
      media_type,
      group_id: group.id,
      rating: 'like',
      tags: [tag],
    })
    await post('/bulk', { ids: [id], action: 'status', value: 'in_progress' })
  }
  const queries = []
  page.on('request', (req) => {
    const url = new URL(req.url())
    if (url.pathname === '/library' || url.pathname === '/page')
      queries.push(Object.fromEntries(url.searchParams))
  })
  const latest = () => ({ media_type: 'all', ...queries.at(-1) })
  await page.goto('/#/media/video')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const shortcuts = page.getByRole('navigation', { name: 'Continue' })
  const library = page.getByRole('navigation', { name: 'Library' })
  const liked = library.getByRole('button', { name: /^Liked(?:\s+\d+)?$/ })
  const topics = page.getByRole('navigation', { name: 'Topics' })
  const search = page.getByRole('searchbox', { name: 'Search' })
  const sort = page.getByLabel('Sort')
  const selection = page.getByRole('region', { name: 'Selected links' })
  const titles = page.locator('article .title')
  const filters = page.locator('button.filters')
  const closePanel = page.getByRole('button', { name: 'Close panel' })

  await shortcuts.getByText('In progress').click()
  await liked.click()
  await topics.getByText(name).click()
  await search.fill(query)
  await filters.click()
  await page.getByLabel('Tag', { exact: true }).fill(tag)
  await closePanel.click()
  await sort.selectOption('Title')
  await expect(titles).toHaveText([query + ' Video'])
  await page.locator('.select-page input').check()
  await expect(selection).toBeVisible()
  await page.getByRole('link', { name: 'Videos', exact: true }).click()
  await expect(selection).toBeVisible()

  async function check(scope, expected) {
    await expect.poll(latest).toMatchObject({
      media_type: scope,
      rating: 'like',
      group_id: String(group.id),
      status: 'in_progress',
      tag,
      query,
      sort: 'Title',
    })
    if (expected.length) await expect(titles).toHaveText(expected)
    else await expect(page.getByText('No matching items')).toBeVisible()
    await expect(search).toHaveValue(query)
    await expect(sort).toHaveValue('Title')
    await expect(selection).toHaveCount(0)
  }
  await page.getByRole('link', { name: 'Books', exact: true }).click()
  await check('book', [query + ' Book'])
  await expect(liked).toHaveAttribute('aria-pressed', 'true')
  await expect(topics.getByText(name)).toHaveAttribute('aria-pressed', 'true')
  await expect(shortcuts.getByText('In progress')).toHaveAttribute('aria-pressed', 'true')
  await openMediaPage(page, 'Films')
  await check('film', [])
  await page.goBack()
  await check('book', [query + ' Book'])
  await page.getByRole('link', { name: 'All media', exact: true }).click()
  await check('all', [query + ' Book', query + ' Video'])
  await page.setViewportSize({ width: 360, height: 780 })
  const picker = page.locator('.media-filter')
  for (const [label, scope, expected] of [
    ['All reading', 'reading', [query + ' Book']],
    ['Video', 'video', [query + ' Video']],
  ]) {
    await picker.locator('summary').click()
    await picker.getByRole('button', { name: label, exact: true }).click()
    await check(scope, expected)
  }
  await filters.click()
  await page.getByRole('group', { name: 'Transcript', exact: true }).getByText('Saved').click()
  await closePanel.click()
  await picker.locator('summary').click()
  await picker.getByRole('button', { name: 'Book', exact: true }).click()
  const notice = page.getByText('Broadcast or transcript filters are active across media pages.')
  await expect(notice).toBeVisible()
  await expect.poll(latest).toMatchObject({ media_type: 'book', captions: 'saved' })
  await expect(page.getByText('No matching items')).toBeVisible()
  await page.getByRole('button', { name: 'Clear source filters' }).click()
  await check('book', [query + ' Book'])
  await expect(notice).toHaveCount(0)
  expect(latest()).not.toHaveProperty('captions')
})

test('favorites, targeted feedback and scoped preferences stay independent', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const response = await request.post('/items', {
    headers,
    data: { urls: [], media_type: 'film', title: 'Favorite test film' },
  })
  const [{ id }] = await response.json()
  await page.goto('/')
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library' }).click()
  const card = page.locator('article[data-item="' + id + '"]')
  await card.getByRole('button', { name: 'Favorite', exact: true }).click()
  await page.getByRole('button', { name: 'Favorites', exact: true }).click()
  await expect(card.locator('.ratings [aria-pressed=true]')).toHaveCount(0)
  await expect(card.getByRole('button', { name: 'Pending' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await card.locator('a.title').click()
  await page.getByRole('button', { name: 'Add comment' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByText('Weak acting').click()
  await expect(dialog.getByText('Poor writing')).toHaveCount(0)
  await dialog.getByText('Save comment').click()
  await expect(page.locator('article .feedback')).toHaveText('Weak acting')
  await page.getByRole('button', { name: 'Favorite', exact: true }).click()
  await page.getByRole('button', { name: 'Back to library' }).click()
  await expect(page.getByRole('heading', { name: /Favorites/ })).toBeVisible()
  await expect(page.getByText('No matching items')).toBeVisible()
  await page.getByRole('button', { name: 'Favorites', exact: true }).click()
  await page.locator('button.filters').click()
  await page.locator('.settings summary').filter({ hasText: 'Feedback reason' }).click()
  await page.locator('.settings').getByText('Weak acting', { exact: true }).click()
  await expect(card).toBeVisible()
  await card.getByRole('checkbox').check()
  await page
    .getByRole('group', { name: 'Bulk action' })
    .getByText('Favorite', { exact: true })
    .click()
  await page.getByRole('group', { name: 'Bulk favorite' }).getByText('Add to Favorites').click()
  await page.getByText('Apply to 1', { exact: true }).click()
  await expect(card.getByRole('button', { name: 'Favorite', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await page.getByRole('button', { name: 'Taste', exact: true }).click()
  await page.getByText('Add override').click()
  await page.getByLabel('Topic tag', { exact: true }).fill('Networks')
  const scope = page.getByRole('group', { name: 'Override 1', exact: true })
  await scope.locator('summary').click()
  await scope.getByRole('button', { name: 'Course', exact: true }).click()
  await scope.getByText('Advanced', { exact: true }).click()
  await page.setViewportSize({ width: 360, height: 760 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  await page.getByText('Save profile').click()
  await expect(page.getByText('Taste profile saved')).toBeVisible()
  const data = await (await request.get('/library', { headers })).json()
  expect(data.taste.profile.overrides).toMatchObject([
    { topic: 'Networks', media_type: 'course', level: 'advanced' },
  ])
  await scope.getByLabel('Topic tag').fill('Unsaved edit')
  await page.getByText('Discard changes').click()
  await expect(scope.getByLabel('Topic tag')).toHaveValue('Networks')
  await scope.getByText('Remove override').click()
  await page.getByText('Save profile').click()
  await expect(page.getByText('Taste profile saved')).toBeVisible()
})

test('review an Open Library edition and remove the match without losing the owner title', async ({
  page,
}) => {
  const work = {
    provider: 'Open Library',
    work_id: 'OL125W',
    title: 'Network Almanac',
    authors: ['Amy East'],
    year: 1984,
  }
  const book = {
    ...work,
    edition_id: 'OL34M',
    year: 1999,
    isbn: '9780306406157',
    languages: ['en'],
    publisher: 'Research Books',
  }
  const searches = []
  await page.route('**/books/search', (route) => {
    const body = route.request().postDataJSON()
    searches.push(body)
    return route.fulfill({
      json: {
        matches: body.isbn
          ? [book]
          : [work, { ...work, work_id: 'OL136W', authors: ['Another writer'] }],
      },
    })
  })
  await page.route('**/books/editions', (route) =>
    route.fulfill({ json: { work, matches: [book], more: false } }),
  )
  await page.setViewportSize({ width: 360, height: 780 })
  await page.goto('/')
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library', exact: true }).click()
  await page.locator('header').getByText('Add media').click()
  const dialog = page.getByRole('dialog')
  await dialog.locator('.media-picker summary').click()
  await dialog.getByRole('button', { name: 'Book', exact: true }).click()
  await dialog.getByLabel('Title or topic').fill('My library title')
  const open = dialog.getByText('Find a book on Open Library')
  await open.click()
  await dialog.getByLabel('Book search title').fill('Network Almanac')
  await dialog.getByLabel('Book author').fill('East')
  expect(searches).toEqual([])
  await dialog.getByText('Search Open Library', { exact: true }).click()
  await expect(dialog.getByText('Another writer')).toBeVisible()
  await dialog.getByText('Review work and editions · OL125W').click()
  await expect(dialog.getByText(/ISBN 9780306406157/)).toBeVisible()
  expect(await dialog.evaluate((node) => node.scrollWidth)).toBeLessThanOrEqual(360)
  await dialog.getByText('Use edition OL34M').click()
  await expect(dialog.getByLabel('Title or topic')).toHaveValue('My library title')
  await expect(dialog.getByLabel('Year', { exact: true })).toHaveValue('1999')
  await dialog.getByText('Save work').click()
  const card = page.locator('article').filter({ hasText: 'My library title' })
  await expect(card.locator('.byline')).toContainText('Book · Amy East · 1999')
  await openActions(card)
  await card.locator('.metadata summary').first().click()
  await expect(card.getByRole('link', { name: 'OL34M' })).toHaveAttribute(
    'href',
    'https://openlibrary.org/books/OL34M',
  )
  await card.getByRole('button', { name: 'Edit title and metadata', exact: true }).click()
  await open.click()
  await dialog.getByLabel('Search by ISBN', { exact: true }).fill('0306406152')
  await dialog.getByText('Find edition by ISBN').click()
  await dialog.getByText('Use edition OL34M').click()
  expect(searches).toEqual([{ title: 'Network Almanac', author: 'East' }, { isbn: '0306406152' }])
  await dialog.getByText('Remove book match').click()
  await dialog.getByText('Save details').click()
  await expect(dialog).not.toBeVisible()
  await expect(card.getByRole('link', { name: 'OL34M' })).toHaveCount(0)
  await expect(card.locator('.byline')).toContainText('Book · Amy East · 1999')
})

test('review Crossref versions, opt into one abstract and keep the publisher link on mobile', async ({
  page,
  request,
}) => {
  const paper = {
    provider: 'Crossref',
    title: 'Routing in meshes',
    authors: ['Jane Wu'],
    publication: 'Mesh reports',
    doi: '10.1234/mesh',
    article_type: 'journal-article',
    published: '2022-06',
    year: 2022,
  }
  const source = { role: 'publisher', url: 'https://press.example.org/papers/mesh' }
  const calls = []
  await page.route('**/papers/search', (route) => {
    const body = route.request().postDataJSON()
    calls.push(body)
    if (body.doi === '10.1234/unknown') return route.fulfill({ json: [] })
    return route.fulfill({
      json: body.doi
        ? [
            {
              paper: { ...paper, abstract: body.abstract_permitted ? 'Short mesh abstract' : '' },
              source,
            },
          ]
        : [
            { paper, source },
            { paper: { ...paper, doi: '10.1234/pre', article_type: 'posted-content' } },
          ],
    })
  })
  await page.setViewportSize({ width: 360, height: 780 })
  await page.goto('/#/media/paper')
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library', exact: true }).click()
  await page.locator('header').getByText('Add media').click()
  const dialog = page.getByRole('dialog')
  const button = (name) => dialog.getByRole('button', { name, exact: true })
  await dialog.getByLabel('Title or topic').fill('My mesh notes')
  await dialog.getByText('Find a paper on Crossref').click()
  await dialog.getByLabel('Paper search title').fill('Routing')
  await dialog.getByLabel('Paper author').fill('Wu')
  expect(calls).toEqual([])
  await button('Search Crossref').click()
  await expect(dialog.getByText(/posted-content/)).toBeVisible()
  const input = dialog.getByLabel('DOI or DOI URL', { exact: true })
  await input.fill('10.1234/unknown')
  await button('Look up DOI').click()
  await expect(dialog.getByText(/No matching Crossref/)).toBeVisible()
  const permission = dialog.getByLabel(/I have permission/)
  await permission.check()
  await input.fill(paper.doi)
  await expect(permission).not.toBeChecked()
  await permission.check()
  await button('Look up DOI').click()
  await dialog.getByText('Abstract', { exact: true }).click()
  await expect(dialog.getByText('Short mesh abstract')).toBeVisible()
  expect(await dialog.evaluate((node) => node.scrollWidth)).toBeLessThanOrEqual(360)
  await button('Use 10.1234/mesh and attach publisher link').click()
  expect(calls).toEqual([
    { title: 'Routing', author: 'Wu' },
    { doi: '10.1234/unknown', abstract_permitted: false },
    { doi: paper.doi, abstract_permitted: true },
  ])
  await expect(dialog.getByLabel('Title or topic')).toHaveValue('My mesh notes')
  await expect(dialog.getByLabel('Alternate URL 1')).toHaveValue(source.url)
  await expect(dialog.getByLabel('DOI', { exact: true })).toHaveValue(paper.doi)
  await button('Save work').click()
  const card = page.locator('article').filter({ hasText: 'My mesh notes' })
  await expect(card.locator('.byline')).toContainText('Paper · Jane Wu · 2022')
  await openActions(card)
  await card.locator('.metadata summary').first().click()
  await expect(card.getByRole('link', { name: paper.doi })).toHaveAttribute(
    'href',
    'https://doi.org/' + paper.doi,
  )
  await card.getByText('Edit title and metadata').click()
  await button('Remove paper match').click()
  await button('Save details').click()
  await expect(dialog).not.toBeVisible()
  const data = await (
    await request.get('/page?query=mesh%20notes', {
      headers: { Authorization: 'Bearer test-owner' },
    })
  ).json()
  expect(data.items[0].identity).toMatchObject({ doi: paper.doi, sources: [source] })
  expect(data.items[0].identity.paper).toBeUndefined()
  expect(data.items[0].rating).toBeNull()
})

test('MusicBrainz lets the owner choose a release track on mobile and keep its ID', async ({
  page,
  request,
}) => {
  const id = (n) => '1a3d4c7e-5d92-4d1d-b353-81245678900' + n
  const album = {
    provider: 'MusicBrainz',
    entity: 'release',
    mbid: id(1),
    artists: [{ name: 'Jo East', mbid: id(2) }],
    title: 'Dawn',
    year: 2022,
    note: 'Remaster',
    country: 'DE',
    format: 'CD',
  }
  const track = {
    ...album,
    title: 'East',
    entity: 'track',
    mbid: id(3),
    release_id: album.mbid,
    recording_id: id(4),
    album: album.title,
    number: 'A1',
    disc: 1,
    length_ms: 196000,
  }
  const calls = []
  await page.route('**/music/search', (route) => {
    calls.push(route.request().postDataJSON())
    return route.fulfill({
      json: { matches: [{ ...album, mbid: id(5), note: 'Original' }, album] },
    })
  })
  await page.route('**/music/tracks', (route) => {
    calls.push(route.request().postDataJSON())
    return route.fulfill({ json: { matches: [track] } })
  })
  await page.setViewportSize({ width: 360, height: 780 })
  await page.goto('/#/media/music')
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByRole('button', { name: 'Open library', exact: true }).click()
  await page.locator('header').getByText('Add media').click()
  const dialog = page.getByRole('dialog')
  const button = (name) => dialog.getByRole('button', { name, exact: true })
  await dialog.getByLabel('Title or topic').fill('My copy of East')
  await dialog.getByText('Find music on MusicBrainz').click()
  await button('Specific release').click()
  await dialog.getByLabel('Music title').fill('Dawn')
  await dialog.getByLabel('Music artist').fill('Jo East')
  expect(calls).toEqual([])
  await button('Search MusicBrainz').click()
  await dialog
    .locator('.result')
    .filter({ hasText: 'Remaster' })
    .getByText('View tracks · Dawn')
    .click()
  await expect(dialog.getByText(/Disc 1 · Track A1/)).toBeVisible()
  await expect(dialog.getByText(/3:16/)).toBeVisible()
  expect(await dialog.evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(360)
  await button('Use track · East').click()
  await expect(dialog.getByLabel('Title or topic')).toHaveValue('My copy of East')
  await expect(dialog.getByLabel('MusicBrainz identifier')).toHaveValue('track/' + track.mbid)
  expect(calls).toEqual([
    { entity: 'release', title: 'Dawn', artist: 'Jo East', page: 1 },
    { release_id: album.mbid },
  ])
  await button('Save work').click()
  const card = page.locator('article').filter({ hasText: 'My copy of East' })
  await expect(card.locator('.byline')).toContainText('Track · Jo East · 2022')
  await openActions(card)
  await card.locator('.metadata summary').first().click()
  await expect(card.getByRole('link', { name: 'Check Cover Art Archive' })).toHaveAttribute(
    'href',
    'https://coverartarchive.org/release/' + album.mbid + '/front-250',
  )
  await card.getByText('Edit title and metadata').click()
  await button('Remove music match').click()
  await button('Save details').click()
  await expect(dialog).not.toBeVisible()
  const data = await (
    await request.get('/page?query=copy%20of%20east', {
      headers: { Authorization: 'Bearer test-owner' },
    })
  ).json()
  expect(data.items[0].identity).toEqual({ unit: 'track', musicbrainz: 'track/' + track.mbid })
  expect(data.items[0].rating).toBeNull()
})
