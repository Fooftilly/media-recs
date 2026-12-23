import { test, expect } from '@playwright/test'
import { openActions } from './cards'
function choice(page, group, name) {
  return page
    .getByRole('group', { name: group, exact: true })
    .getByRole('button', { name, exact: true })
}
async function login(page) {
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await expect(page.locator('header')).toBeVisible()
}
test('add, rate, comment, tag, organize, filter, export and lock', async ({ page }) => {
  await login(page)
  await page.getByRole('button', { name: 'New group', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'New group' })).toBeVisible()
  await page.getByLabel('Topic name').fill('Labs')
  await page.getByText('Create group').click()
  await expect(page.getByText('Labs', { exact: true })).toBeVisible()
  await page.locator('header').getByRole('button', { name: 'Add media' }).click()
  await page.getByPlaceholder('https://…').fill('https://example.org/manual')
  await page.getByLabel('Title or topic').fill('Network manual')
  await page.getByPlaceholder('Networking, tutorials').fill('routers')
  await choice(page, 'Group', 'Labs').click()
  await page.getByText('Save links').click()
  const row = page.locator('article').filter({ hasText: 'Network manual' })
  await openActions(row)
  await expect(row.getByText('Groups (1)')).toBeVisible()
  await row.getByRole('button', { name: 'Dislike', exact: true }).click()
  await expect(row.getByRole('button', { name: 'Dislike', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await row.getByRole('button', { name: 'Add comment', exact: true }).click()
  await page.getByLabel('What should').fill('Too theoretical')
  await page.getByText('Save comment').click()
  await expect(row.getByText('Too theoretical')).toBeVisible()
  await page.getByText('Filters', { exact: true }).click()
  await page.getByLabel('Tag', { exact: true }).fill('missing')
  await expect(page.getByText('No matching items')).toBeVisible()
  await expect(row).toHaveCount(0)
  await page.getByLabel('Tag', { exact: true }).fill('routers')
  await expect(row).toHaveCount(1)
  await page.getByText('Library tools').click()
  const downloaded = page.waitForEvent('download')
  await page.getByText('Export JSON').click()
  expect((await downloaded).suggestedFilename()).toMatch(/json$/)
  await page.getByRole('button', { name: 'Lock library', exact: true }).click()
  await expect(page.getByText('Open library')).toBeVisible()
})

test('mobile cross-page selection and atomic bulk edits', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 845 })
  await login(page)
  await page.locator('header').getByRole('button', { name: 'Add media' }).click()
  await page
    .getByPlaceholder('https://…')
    .fill(Array.from({ length: 11 }, (_, i) => 'https://example.org/batch/' + i).join('\n'))
  await page.getByText('Preview links').click()
  await page.getByText('Import selected (11)').click()
  await page.getByLabel('Search', { exact: true }).fill('/batch/')
  await page.getByLabel('View options').click()
  await choice(page, 'Browsing', 'Pages').click()
  await choice(page, 'Page size', '10').click()
  await expect(page.getByText('1 / 2 · 11 results')).toBeVisible()
  await page.getByLabel('Select page').check()
  await page.getByText('Next', { exact: true }).click()
  await expect(page.getByText('2 / 2 · 11 results')).toBeVisible()
  await page.getByLabel('Select page').check()
  await choice(page, 'Bulk rating', 'Neutral').click()
  await page.getByText('Apply to 11').click()
  await expect(page.getByText('Selection updated')).toBeVisible()
  await page.getByLabel('Toggle navigation').click()
  await expect(page.locator('aside')).toContainText('Neutral 11')
  await expect(page.locator('article .neutral')).toHaveAttribute('aria-pressed', 'true')
})
test('an idle tab receives new rules and rejects a stale comment', async ({ page, context }) => {
  const second = await context.newPage()
  await login(page)
  await login(second)
  await page.getByText('Preferences').click()
  await second.getByText('Preferences').click()
  await page.getByPlaceholder('Topic phrase').fill('unwanted')
  await page.getByText('Save rule').click()
  await expect(second.getByText(/exclude · topic · unwanted/)).toBeVisible()
  await page.locator('header').getByRole('button', { name: 'Add media' }).click()
  await page.getByPlaceholder('https://…').fill('https://example.org/shared')
  await page.getByText('Save links').click()
  for (const tab of [second, page]) {
    await tab
      .locator('article')
      .filter({ hasText: 'example.org/shared' })
      .getByRole('button', { name: 'Add comment', exact: true })
      .click()
    await tab.getByLabel('What should').fill(tab === page ? 'newer' : 'stale')
  }
  await page.getByText('Save comment').click()
  await expect(page.getByText('Comment saved')).toBeVisible()
  await second.getByText('Save comment').click()
  await expect(second.locator('dialog [role=alert]')).toContainText('changed')
  await expect(second.getByLabel('What should')).toHaveValue('stale')
})

test('edit metadata, manage tags, issue and revoke a key, and delete a link', async ({ page }) => {
  await login(page)
  await page.locator('header').getByRole('button', { name: 'Add media' }).click()
  await page.getByPlaceholder('https://…').fill('https://example.org/metadata')
  await page.getByText('Save links').click()
  const item = page
    .locator('article')
    .filter({ has: page.locator('a[href="https://example.org/metadata"]') })
  await openActions(item)
  await item.locator('details.metadata > summary').click()
  await item.getByText('Edit title and metadata').click()
  await page.getByLabel('Library title').fill('Example article')
  await page.getByLabel('Duration (seconds)').fill('90')
  await page.getByText('Save details').click()
  await expect(item.getByRole('link', { name: 'Example article', exact: true })).toBeVisible()
  await openActions(item)
  await item.getByRole('button', { name: 'Add tags', exact: true }).click()
  await page.getByPlaceholder('Networking, tutorials').fill('TCP')
  await page.getByText('Save tags').click()
  page.on('dialog', (d) => d.accept())
  await item.getByLabel('Remove tag TCP').click()
  await expect(item.getByLabel('Remove tag TCP')).toHaveCount(0)
  await page.getByText('Agents', { exact: true }).click()
  await page.getByPlaceholder('Unique agent name').fill('Reader')
  await page.getByText('Issue key').click()
  await expect(page.locator('.panel code')).toBeVisible()
  await page.getByText('Revoke', { exact: true }).click()
  await expect(page.locator('.panel code')).toHaveCount(0)
  await item.getByRole('button', { name: 'Move to recycle bin', exact: true }).click()
  await expect(item).toHaveCount(0)
})

test('a delayed group switch cannot select or change the previous group', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const create = async (name) => {
    const group = await request.post('/groups', { headers, data: { name } })
    const { id } = await group.json()
    const result = await request.post('/items', {
      headers,
      data: { urls: ['https://example.org/' + name], title: name, group_id: id, rating: 'like' },
    })
    const [item] = await result.json()
    return { group: id, item: item.id }
  }
  const old = await create('Previous')
  const next = await create('Target')
  await login(page)
  await page.locator('aside').getByText('Previous', { exact: true }).click()
  await expect(page.locator('article')).toHaveCount(1)
  await expect(page.locator('article a.title')).toContainText('Previous')
  const started = Promise.withResolvers()
  const release = Promise.withResolvers()
  await page.route('**/library?*', async (route) => {
    if (new URL(route.request().url()).searchParams.get('group_id') === String(next.group)) {
      started.resolve()
      await release.promise
    }
    await route.continue()
  })
  const select = page.getByLabel('Select loaded')
  await page.locator('aside').getByText('Target', { exact: true }).click()
  try {
    await started.promise
    await expect(select).toBeDisabled()
    await select.evaluate((box) => box.click())
    await expect(page.locator('article')).toHaveCount(0)
    await expect(page.getByLabel('Bulk action')).toHaveCount(0)
  } finally {
    release.resolve()
  }
  await expect(page.locator('article a.title')).toContainText('Target')
  await select.check()
  await choice(page, 'Bulk rating', 'Dislike').click()
  const sent = page.waitForRequest('**/bulk')
  await page.getByText('Apply to 1', { exact: true }).click()
  expect((await sent).postDataJSON().ids).toEqual([next.item])
  await expect(page.getByText('Selection updated')).toBeVisible()
  const previous = await request.get('/library?group_id=' + old.group, { headers })
  expect((await previous.json()).items[0].rating).toBe('like')
})

test('deleting the last row on a page keeps subsequent refreshes on the returned page', async ({
  page,
  request,
}) => {
  const result = await request.post('/items', {
    headers: { Authorization: 'Bearer test-owner' },
    data: {
      urls: Array.from({ length: 11 }, (_, i) => 'https://example.org/clamp/' + i),
      rating: 'like',
    },
  })
  expect(result.ok()).toBe(true)
  await login(page)
  await page.getByLabel('Search', { exact: true }).fill('/clamp/')
  await page.getByLabel('View options').click()
  await choice(page, 'Browsing', 'Pages').click()
  await choice(page, 'Page size', '10').click()
  await expect(page.getByText('1 / 2 · 11 results')).toBeVisible()
  await page.getByRole('button', { name: 'Next', exact: true }).click()
  await expect(page.getByText('2 / 2 · 11 results')).toBeVisible()
  page.once('dialog', (dialog) => dialog.accept())
  await openActions(page.locator('article'))
  await page
    .locator('article')
    .getByRole('button', { name: 'Move to recycle bin', exact: true })
    .click()
  await expect(page.getByText('1 / 1 · 10 results')).toBeVisible()
  await expect(page.getByLabel('Select page')).toBeEnabled()
  const next = page.waitForRequest('**/library?*')
  await page.locator('header').getByRole('button', { name: 'Refresh', exact: true }).click()
  expect(new URL((await next).url()).searchParams.get('page')).toBe('1')
})

test('re-login at the same origin requires a fresh selection even with matching IDs and versions', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const result = await request.post('/items', {
    headers,
    data: { urls: ['https://example.org/session'], title: 'Original link', rating: 'like' },
  })
  const [{ id }] = await result.json()
  const snapshot = await (await request.get('/library', { headers })).json()
  const original = snapshot.items.find((item) => item.id === id)
  const replacement = { ...original, title: 'New library link', url: 'https://example.org/new' }
  let restarted = false
  await page.route('**/library?*', async (route) => {
    const key = route.request().headers().authorization
    if (restarted && key !== 'Bearer next-owner')
      return route.fulfill({ status: 401, json: { detail: 'Expired' } })
    return route.fulfill({
      json: { ...snapshot, items: [restarted ? replacement : original], total: 1 },
    })
  })
  const submitted = []
  await page.route('**/bulk', (route) => {
    submitted.push(route.request().postDataJSON())
    return route.fulfill({ json: {} })
  })
  await login(page)
  const select = page.getByLabel('Select item ' + id, { exact: true })
  await select.check()
  await choice(page, 'Bulk action', 'Move to recycle bin').click()
  await page.getByText('Metadata queue', { exact: true }).click()
  await page.getByLabel('Refresh after days').fill('99')
  restarted = true
  await page.locator('header').getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByRole('alert')).toHaveText('Expired')
  await page.locator('input[type=password]').fill('next-owner')
  await page.getByText('Open library').click()
  await expect(page.locator('article a.title')).toContainText('New library link')
  await expect(select).not.toBeChecked()
  await expect(page.getByLabel('Bulk action')).toHaveCount(0)
  await expect(page.getByLabel('Refresh after days')).toHaveCount(0)
  await page.getByText('Metadata queue', { exact: true }).click()
  await expect(page.getByLabel('Refresh after days')).toHaveValue(String(snapshot.settings.days))
  expect(submitted).toEqual([])
  await select.check()
  await choice(page, 'Bulk rating', 'Neutral').click()
  await page.getByText('Apply to 1', { exact: true }).click()
  await expect(page.getByText('Selection updated')).toBeVisible()
  expect(submitted).toEqual([
    expect.objectContaining({
      ids: [id],
      versions: { [id]: original.edit_version },
      action: 'rate',
    }),
  ])
})

test('video cards keep ratings, status and layout independent on desktop and mobile', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const result = await request.post('/items', {
    headers,
    data: {
      urls: ['https://youtu.be/abcdefghijk'],
      title: 'Making steel',
      rating: 'like',
      tags: ['Steelmaking'],
    },
  })
  expect(result.ok()).toBe(true)
  await login(page)
  const card = page.locator('article').filter({ hasText: 'Making steel' })
  const watch = card.getByRole('button', { name: 'Watched' })
  const like = card.getByRole('button', { name: 'Like', exact: true })
  await expect(card.locator('img')).toHaveCount(0)
  await expect(card.locator('a.source')).toHaveAttribute('href', /abcdefghijk/)
  await watch.click()
  await expect(watch).toHaveAttribute('aria-pressed', 'true')
  await expect(like).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'List view' }).click()
  await expect(page.locator('.feed.list')).toBeVisible()
  await page.setViewportSize({ width: 360, height: 760 })
  await page.getByRole('button', { name: 'Filters', exact: true }).click()
  await choice(page, 'Content', 'Video').click()
  await choice(page.locator('.settings'), 'Status', 'Completed').click()
  await choice(page, 'Saved tags', 'Steelmaking').click()
  await expect(card).toHaveCount(1)
  await expect(card.locator('select')).toHaveCount(0)
  await page.getByRole('button', { name: 'Grid view' }).click()
  await expect(page.locator('.feed.grid')).toBeVisible()
  await expect(like).toHaveAttribute('aria-pressed', 'true')
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  await choice(page.locator('.settings'), 'Status', 'All').click()
  await card.getByRole('button', { name: 'Pending' }).click()
  await expect(card.getByRole('button', { name: 'Pending' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(like).toHaveAttribute('aria-pressed', 'true')
})

test('thumbnail selection keeps the grid still and Escape respects the editor', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const result = await request.post('/items', {
    headers,
    data: {
      urls: ['https://example.org/pick/one', 'https://example.org/pick/two'],
      rating: 'like',
    },
  })
  expect(result.ok()).toBe(true)
  await login(page)
  await page.getByLabel('Search', { exact: true }).fill('example.org/pick/')
  const items = page.locator('article')
  await expect(items).toHaveCount(2)
  const first = items.first()
  const box = await first.boundingBox()
  await first.getByRole('checkbox').check()
  await expect(page.getByText('1 selected', { exact: true })).toBeVisible()
  expect((await first.boundingBox()).y).toBe(box.y)
  await expect(page.getByLabel('Select loaded')).toHaveJSProperty('indeterminate', true)
  await expect(page.getByText('Apply to 1', { exact: true })).toBeDisabled()
  await items.last().locator('.preview').click()
  await expect(page.getByLabel('Select loaded')).toBeChecked()
  await expect(page.getByText('2 selected', { exact: true })).toBeVisible()
  await page.getByLabel('Minimize actions').click()
  await expect(page.getByLabel('Bulk rating')).toBeHidden()
  await openActions(first)
  await first.getByRole('button', { name: 'Edit details' }).click()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByText('2 selected', { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByLabel('Bulk action')).toHaveCount(0)
  await expect(first.locator('a.source')).toHaveAttribute('href', /example.org\/pick\//)
})

test('the mobile editor shows cached metadata and sends only owner changes', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const result = await request.post('/items', {
    headers,
    data: { urls: ['https://youtu.be/h9lTjGe7n01'], rating: 'neutral' },
  })
  expect(result.ok()).toBe(true)
  const [{ id }] = await result.json()
  // Supply a completed lookup without contacting YouTube on CI.
  await page.route('**/library?*', async (route) => {
    const response = await route.fetch()
    const data = await response.json()
    const row = data.items.find((i) => i.id === id)
    if (row)
      Object.assign(row, {
        metadata_status: 'ready',
        metadata: {
          title: 'Inside the mill',
          channel: 'Foundry',
          description: 'Steel production',
          duration_seconds: 91,
          comment_count: 0,
        },
      })
    await route.fulfill({ response, json: data })
  })
  await page.setViewportSize({ width: 360, height: 740 })
  await login(page)
  const item = page.locator('article').filter({ hasText: 'Inside the mill' })
  await openActions(item)
  await item.getByRole('button', { name: 'Edit details' }).click()
  const editor = page.getByRole('dialog')
  await expect(editor.getByLabel('Video title', { exact: true })).toHaveValue('Inside the mill')
  await expect(editor.getByLabel('Duration (seconds)')).toHaveValue('91')
  await expect(editor.getByLabel('Description')).toHaveValue('Steel production')
  await editor.getByLabel('Channel', { exact: true }).fill('New channel')
  await editor.getByLabel('Reset Channel to source').click()
  await expect(editor.getByLabel('Channel', { exact: true })).toHaveValue('Foundry')
  await editor.getByLabel('Description').fill('My correction')
  await expect(editor.getByText('Save details')).toBeInViewport()
  expect(await editor.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  const save = page.waitForRequest('**/items/' + id + '/details')
  await editor.getByText('Save details').click()
  expect((await save).postDataJSON().corrections).toEqual({ description: 'My correction' })
  await expect(page.getByText('Details saved')).toBeVisible()
  const row = (await (await request.get('/page?query=h9lTjGe7n01', { headers })).json()).items[0]
  expect(row.corrections).toEqual({ description: 'My correction' })
  // The post-save refresh may still be reading the intercepted response.
  await page.unrouteAll({ behavior: 'wait' })
})

test('edit taste in two tabs and save structured feedback on mobile', async ({ page, context }) => {
  const other = await context.newPage()
  await login(page)
  await login(other)
  for (const tab of [other, page])
    await tab.getByRole('button', { name: 'Taste', exact: true }).click()
  await other.getByLabel('Topics you enjoy').fill('Unsaved interest')
  await page.getByLabel('Topics you enjoy').fill('Networks')
  await choice(page, 'Discovery', 'Explore more').click()
  await page.getByLabel('Min minutes').fill('20')
  await page.getByLabel('Max minutes').fill('10')
  await expect(page.getByText('Save profile')).toBeDisabled()
  await page.getByLabel('Max minutes').fill('50')
  await page.getByText('Save profile').click()
  await expect(page.getByText('Taste profile saved')).toBeVisible()
  await expect(other.getByText('Load saved profile', { exact: true })).toBeVisible()
  await expect(other.getByLabel('Topics you enjoy')).toHaveValue('Unsaved interest')
  await expect(other.getByText('Save profile')).toBeDisabled()
  await other.getByText('Load saved profile', { exact: true }).click()
  await expect(other.getByLabel('Topics you enjoy')).toHaveValue('Networks')
  await expect(choice(other, 'Discovery', 'Explore more')).toHaveAttribute('aria-pressed', 'true')
  await other.close()
  await page.setViewportSize({ width: 360, height: 740 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.getByText('Add examples').click()
  await page.getByPlaceholder('https://…').fill('https://example.org/learning')
  await page.getByText('Save links').click()
  const row = page.locator('article').filter({ hasText: 'example.org/learning' })
  await row.getByRole('button', { name: 'Add comment' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByText('Technical depth').click()
  await dialog.getByText('Too long').click()
  expect(await dialog.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await dialog.getByText('Save comment').click()
  await expect(row.getByText('Technical depth · Too long')).toBeVisible()
  await row.getByRole('button', { name: 'Edit comment' }).click()
  await expect(dialog.getByText('Technical depth')).toHaveAttribute('aria-pressed', 'true')
  await dialog.getByText('Technical depth').click()
  await dialog.getByText('Cancel').click()
  await expect(row.getByText('Technical depth · Too long')).toBeVisible()
})

test.describe('safe save and recycle actions', () => {
  test.use({ hasTouch: true })
  test('manual saves default to unrated, and tag clicks browse rather than remove', async ({
    page,
    request,
  }) => {
    const headers = { Authorization: 'Bearer test-owner' }
    const url = 'https://example.org/safe-save/default'
    const tag = 'safe-save-topic'
    await login(page)
    const add = page.locator('header').getByRole('button', { name: 'Add media' })
    const dialog = page.getByRole('dialog')
    const unrated = dialog.getByRole('button', { name: 'Unrated', exact: true })
    const like = dialog.getByRole('button', { name: 'Like', exact: true })
    async function save(urls, rate = false) {
      await add.click()
      await expect(unrated).toHaveAttribute('aria-pressed', 'true')
      await dialog.getByPlaceholder('https://…').fill(urls.join('\n'))
      await dialog.getByPlaceholder('Networking, tutorials').fill(tag)
      if (rate) {
        await like.click()
        await expect(like).toHaveAttribute('aria-pressed', 'true')
      }
      const saved = page.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === (urls.length > 1 ? '/import/commit' : '/items') &&
          response.request().method() === 'POST',
      )
      if (urls.length > 1) {
        await dialog.getByText('Preview links').click()
        await expect(dialog.getByLabel('Select row 1')).toBeDisabled()
        await dialog.getByText('Import selected (2)').click()
      } else await dialog.getByText('Save links').click()
      const response = await saved
      expect(response.ok()).toBeTruthy()
      const body = response.request().postDataJSON()
      expect((urls.length > 1 ? body.source : body).rating).toBe(rate ? 'like' : null)
      await expect(dialog).not.toBeVisible()
    }
    const card = page
      .locator('article')
      .filter({ has: page.locator('a.source[href="' + url + '"]') })
    await save([url])
    await expect(card).toBeVisible()
    await expect(card.locator('.ratings [aria-pressed="true"]')).toHaveCount(0)
    await save([url], true)
    await expect(card.locator('.like')).toHaveAttribute('aria-pressed', 'true')
    await save([url, url + '/second', url + '/third'])
    await expect(page.locator('.notice')).toContainText('2 added')
    const data = await (await request.get('/page', { headers, params: { tag, size: 25 } })).json()
    expect(data.items.map((item) => item.rating).sort()).toEqual(['like', null, null])
    expect(data.items.every((item) => item.status === 'pending')).toBeTruthy()

    await page.setViewportSize({ width: 390, height: 845 })
    const browse = card.getByRole('button', { name: 'Browse tag ' + tag })
    await browse.focus()
    await browse.press('Enter')
    await expect(page.locator('article')).toHaveCount(3)
    await expect(card.getByRole('button', { name: 'Remove tag ' + tag })).toBeVisible()
    page.once('dialog', (d) => d.accept())
    await card.getByRole('button', { name: 'Remove tag ' + tag }).tap()
    await expect(card).toHaveCount(0)
    await expect(page.locator('article')).toHaveCount(2)
  })

  test('single and bulk recycle actions undo their own records', async ({ page, request }) => {
    const headers = { Authorization: 'Bearer test-owner' }
    const prefix = 'https://example.org/recycle-action/'
    const result = await request.post('/items', {
      headers,
      data: {
        urls: [prefix + 'a', prefix + 'b', prefix + 'c'],
        rating: 'like',
        tags: ['undo-test'],
      },
    })
    expect(result.ok()).toBeTruthy()
    const [a, b, c] = await result.json()
    await login(page)
    const search = page.getByRole('searchbox', { name: 'Search' })
    await search.fill(prefix)
    const cards = page.locator('article')
    await expect(cards).toHaveCount(3)
    const card = (id) =>
      cards.filter({ has: page.getByLabel('Select item ' + id, { exact: true }) })
    const undo = page.getByRole('button', { name: 'Undo move to recycle bin' })
    page.once('dialog', (d) => d.accept())
    await openActions(card(a.id))
    const recycle = card(a.id).getByRole('button', { name: 'Move to recycle bin' })
    await recycle.focus()
    await expect(recycle).toBeFocused()
    await recycle.press('Enter')
    await expect(card(a.id)).toHaveCount(0)
    await expect(undo).toBeVisible()

    // An unrelated successful edit must not hide the pending recycle receipt.
    await page.setViewportSize({ width: 390, height: 845 })
    await openActions(card(c.id))
    await card(c.id).getByRole('button', { name: 'Add tags' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByPlaceholder('Networking, tutorials').fill('undo-other-edit')
    await dialog.getByRole('button', { name: 'Save tags' }).click()
    await expect(dialog).not.toBeVisible()
    await expect(page.getByRole('status').filter({ hasText: 'Tags saved' })).toBeVisible()
    const notices = page.locator('.notice')
    await expect(notices).toHaveCount(2)
    await expect(undo).toBeVisible()
    const [generic, recycleNotice] = await notices.evaluateAll((elements) =>
      elements.map((element) => element.getBoundingClientRect().toJSON()),
    )
    expect(generic.bottom).toBeLessThan(recycleNotice.top)
    expect(recycleNotice.right).toBeLessThanOrEqual(390)
    const later = await request.delete('/items/' + b.id, { headers })
    expect(later.ok()).toBeTruthy()
    await undo.focus()
    await expect(undo).toBeFocused()
    await undo.press('Enter')
    await expect(card(a.id).locator('.like')).toHaveAttribute('aria-pressed', 'true')
    await expect(card(b.id)).toHaveCount(0)
    await expect(card(a.id).getByRole('button', { name: 'Browse tag undo-test' })).toBeVisible()
    await expect(undo).toHaveCount(0)

    await card(a.id)
      .getByLabel('Select item ' + a.id)
      .check()
    await card(c.id)
      .getByLabel('Select item ' + c.id)
      .check()
    await choice(page, 'Bulk action', 'Move to recycle bin').click()
    page.once('dialog', (d) => d.accept())
    await page.getByRole('button', { name: 'Apply to 2' }).tap()
    await expect(cards).toHaveCount(0)
    await expect(undo).toBeVisible()
    await undo.tap()
    await expect(cards).toHaveCount(2)
    await expect(card(a.id)).toBeVisible()
    await expect(card(c.id)).toBeVisible()
    await expect(card(b.id)).toHaveCount(0)
    await expect(page.getByRole('region', { name: 'Selected links' })).toHaveCount(0)
    await expect(undo).toHaveCount(0)
  })
})

test('desktop pairing handles a rejected code, opens the library and clears access on lock', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const code = '0123456789'
  let calls = 0
  await page.route('**/pair', async (route) => {
    const req = route.request()
    expect(req.method()).toBe('POST')
    expect(req.headers().authorization).toBe('Bearer ' + code)
    expect(req.url()).not.toContain(code)
    calls++
    if (calls === 1)
      return route.fulfill({
        status: 401,
        json: { detail: 'Incorrect code. Check the desktop terminal.' },
      })
    return route.fulfill({ json: { key: 'test-owner' } })
  })
  await page.goto('/#/pair')
  const field = page.getByLabel('Pairing code')
  await field.fill(code)
  await field.press('Enter')
  await expect(page.getByRole('alert')).toContainText('Incorrect code')
  await expect(field).toHaveValue('')
  await field.fill(code)
  await page.getByRole('button', { name: 'Pair browser' }).click()
  await expect(page.getByRole('banner')).toBeVisible()
  expect(page.url()).not.toContain('test-owner')
  expect(page.url()).not.toContain(code)
  expect(await page.evaluate(() => JSON.stringify(sessionStorage))).not.toContain(code)
  await page.getByLabel('Lock library').click()
  await expect(page.getByLabel('Owner key')).toHaveValue('')
  expect(await page.evaluate(() => sessionStorage.getItem('owner'))).toBeNull()
  await page.goto('/#/pair')
  await page.getByText('Use owner key').click()
  await expect(page.getByLabel('Owner key')).toBeVisible()
  expect(calls).toBe(2)
})
