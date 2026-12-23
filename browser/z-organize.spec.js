import { Buffer } from 'node:buffer'
import { test, expect } from '@playwright/test'
import { openActions } from './cards'

test('browse a channel shared by a video and a page', async ({ page, request }) => {
  const headers = { Authorization: 'Bearer test-owner' }
  for (const [url, title, rating] of [
    ['https://youtu.be/0mixedlab01', 'Lab video', 'like'],
    ['https://example.org/mixed-lab', 'Lab article', 'dislike'],
  ]) {
    const added = await request.post('/items', { headers, data: { urls: [url], title, rating } })
    expect(added.ok()).toBeTruthy()
    const [{ id }] = await added.json()
    const edited = await request.put('/items/' + id + '/details', {
      headers,
      data: { title, corrections: { channel: 'Mixed Lab' } },
    })
    expect(edited.ok()).toBeTruthy()
  }
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  await button('Organize').click()
  await button('Creators').click()
  await expect(page.getByText('name:mixed lab · 2 links · 1 liked of 2 rated')).toBeVisible()
  await button('Mixed Lab').click()
  await expect(page.getByText('Lab article · dislike')).toBeVisible()
  await expect(page.getByText('Lab video · like')).toBeVisible()
  await button('Browse creator').click()
  await expect(page.locator('article a.title')).toHaveText(['Lab article', 'Lab video'])
})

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
  await page.getByRole('navigation', { name: 'Continue' }).getByText('Save for later').click()
  await expect(page.locator('article')).toHaveCount(1)
  page.once('dialog', (d) => d.accept())
  await openActions(item)
  await item.getByRole('button', { name: 'Move to recycle bin', exact: true }).click()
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
  await page.getByRole('navigation', { name: 'Continue' }).getByText('Save for later').click()
  await page.getByLabel('View options').click()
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

test('open smart group follows tag rename and undo across tabs until filters change', async ({
  page,
  request,
  context,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const tag = 'active-view-tag'
  const renamed = 'renamed-view-tag'
  expect(
    (
      await request.post('/items', {
        headers,
        data: {
          urls: ['https://example.org/active-view'],
          tags: [tag],
          rating: 'like',
        },
      })
    ).ok(),
  ).toBeTruthy()
  expect(
    (
      await request.post('/views', {
        headers,
        data: {
          name: 'Active view',
          kind: 'smart',
          spec: { tags_all: tag },
        },
      })
    ).ok(),
  ).toBeTruthy()
  const other = await context.newPage()
  const button = (tab, name) => tab.getByRole('button', { name, exact: true })
  for (const tab of [page, other]) {
    await tab.goto('/')
    await tab.locator('input[type=password]').fill('test-owner')
    await tab.getByText('Open library').click()
    await button(tab, 'Active view').click()
    await expect(tab.locator('article')).toHaveCount(1)
  }
  await button(page, /^Filters/).click()
  const rules = page.getByLabel('All tags', { exact: true })
  await expect(rules).toHaveValue(tag)
  await button(other, 'Organize').click()
  const rename = async () => {
    await button(other, 'Tags').click()
    await button(other, tag + ' · 1').click()
    await other.getByPlaceholder('New or existing tag').fill(renamed)
    other.once('dialog', (d) => d.accept())
    await button(other, 'Rename or merge').click()
  }
  await rename()
  await expect(rules).toHaveValue(renamed)
  await expect(other.getByRole('button', { name: renamed + ' · 1', exact: true })).toBeVisible()
  await button(other, 'Recycle bin').click()
  await button(other, 'Undo').first().click()
  await expect(rules).toHaveValue(tag)
  await expect(page.locator('article')).toHaveCount(1)
  await rules.fill('manual-override')
  await expect(page.locator('article')).toHaveCount(0)
  const updated = page.waitForResponse(
    (r) => r.url().includes('/library?') && r.url().includes('manual-override'),
  )
  await rename()
  await updated
  await expect(rules).toHaveValue('manual-override')
  await expect(page.locator('article')).toHaveCount(0)
})

test('merge suggestions preserve the spelling of a 60-character Unicode tag', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const prefix = 'Straße ' + 'x'.repeat(52)
  const source = prefix + 'a'
  const target = prefix + 'B'
  for (const tag of [source, target]) {
    const response = await request.post('/items', {
      headers,
      data: {
        urls: ['https://example.org/unicode-suggestion/' + tag.at(-1)],
        rating: 'like',
        tags: [tag],
      },
    })
    expect(response.ok()).toBeTruthy()
  }
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  await button('Organize').click()
  await button('Tags').click()
  await page.getByPlaceholder('Search tags').fill(prefix)
  await button(target).click()
  await expect(page.getByPlaceholder('New or existing tag')).toHaveValue(target)
  page.once('dialog', (d) => d.accept())
  await button('Rename or merge').click()
  await expect(button(target + ' · 2')).toBeVisible()
  await expect(button(source + ' · 1')).toHaveCount(0)
})

test('portable replacement validates before confirmation and respects cancellation', async ({
  page,
}) => {
  let requests = 0
  await page.route('**/import', (route) => {
    requests++
    return route.fulfill({ json: { added: 0, existing: 0 } })
  })
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  const button = (name) => page.getByRole('button', { name, exact: true })
  await button('Library tools').click()
  await page.getByLabel('Choose archive').setInputFiles({
    name: 'saved.json',
    mimeType: 'application/json',
    buffer: Buffer.from(
      JSON.stringify({ version: 'yt-recs/1', items: [], count: 0, groups: [], rules: [] }),
    ),
  })
  await button('Replace from archive').click()
  const warning = page.getByRole('alert').filter({ hasText: 'full SQLite backup' })
  await expect(warning).toBeVisible()
  const message = await warning.innerText()
  for (const phrase of [
    'saved searches',
    'smart groups',
    'queue and its order',
    'recycle bin',
    'JSON and CSV',
    'Manual lookups',
  ]) {
    expect(message).toContain(phrase)
  }
  await button('Preview archive').click()
  await expect(page.getByText(/JSON · compatible with yt-recs/)).toBeVisible()
  expect(requests).toBe(0)
  const submit = async (accept) => {
    const dialog = page.waitForEvent('dialog')
    const click = button('Import file').click()
    const prompt = await dialog
    const text = prompt.message()
    const sent = requests
    if (accept) await prompt.accept()
    else await prompt.dismiss()
    await click
    expect(text).toContain(message)
    expect(sent).toBe(0)
  }
  await submit(false)
  expect(requests).toBe(0)
  await submit(true)
  await expect.poll(() => requests).toBe(1)
})

test('Save for later cancels a drag during a write and restores controls afterwards', async ({
  page,
  request,
}) => {
  const headers = { Authorization: 'Bearer test-owner' }
  const added = await request.post('/items', {
    headers,
    data: {
      urls: ['https://example.org/busy-queue/1', 'https://example.org/busy-queue/2'],
      rating: 'neutral',
    },
  })
  const items = await added.json()
  for (const { id } of items)
    expect(
      (await request.post('/later/' + id, { headers, data: { action: 'add' } })).ok(),
    ).toBeTruthy()
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByRole('navigation', { name: 'Continue' }).getByText('Save for later').click()
  await page.getByLabel('Search', { exact: true }).fill('busy-queue')
  const cards = page.locator('article')
  await expect(cards).toHaveCount(2)
  const first = cards.first(),
    second = cards.last()
  const toggle = first.locator('button[aria-label="Remove from saved queue"]')
  await expect(first).toHaveAttribute('draggable', 'true')
  const drag = await page.evaluateHandle(() => new DataTransfer())
  const gate = Promise.withResolvers()
  const started = Promise.withResolvers()
  await page.route('**/items/*', async (route) => {
    started.resolve()
    await gate.promise
    await route.continue()
  })
  const writes = []
  page.on('request', (r) => {
    if (r.url().includes('/later/')) writes.push(r.postDataJSON().action)
  })
  await first.dispatchEvent('dragstart', { dataTransfer: drag })
  await first.getByRole('button', { name: 'Like', exact: true }).click()
  await started.promise
  try {
    await expect(toggle).toBeDisabled()
    await expect(first).toHaveAttribute('draggable', 'false')
    await second.dispatchEvent('drop', { dataTransfer: drag })
  } finally {
    gate.resolve()
  }
  await expect(toggle).toBeEnabled()
  await expect(first).toHaveAttribute('draggable', 'true')
  await expect(page.getByRole('alert')).toContainText('Queue move cancelled')
  expect(writes).toEqual([])
  await second.dragTo(first)
  await expect(first.locator('a.source')).toHaveAttribute(
    'href',
    'https://example.org/busy-queue/2',
  )
  await toggle.click()
  await expect(cards).toHaveCount(1)
  expect(writes).toEqual(['before', 'remove'])
})

test('owner can verify a full recovery point and preview an offline restore', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByLabel('Owner key').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByLabel('Toggle navigation').click()
  await page.getByRole('button', { name: 'Library tools' }).click()
  const panel = page.getByRole('region', { name: 'Full library backups' })
  await panel.getByText('Create full backup').click()
  await expect(panel.getByRole('status')).toContainText('Verified backup saved')
  const path = await panel.locator('li code').innerText()
  expect(path).toMatch(/manual-\d+\.sqlite3$/)
  await panel.getByText('List full backups').click()
  await expect(panel.getByRole('status')).toHaveCount(0)
  await panel.getByRole('button', { name: /Preview restore/ }).click()
  await expect(panel.getByRole('status')).toContainText('Restore preview')
  await expect(panel.getByText(/revokes named agent/)).toBeVisible()
  await expect(panel.getByText(/--replace/)).toHaveCount(0)
  await panel.getByRole('checkbox').check()
  await expect(panel.getByText(/--replace/)).toContainText(path)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
