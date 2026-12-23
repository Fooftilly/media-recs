import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import process from 'node:process'
import { test, expect } from '@playwright/test'

// These tests restart the app, so they run their own server beside the shared one.
let folder, server, home

async function start(baseURL, key) {
  const port = Number(new URL(baseURL).port) + 100
  home = 'http://127.0.0.1:' + port
  server = spawn('python', ['-m', 'browser.server'], {
    stdio: 'ignore',
    env: {
      ...process.env,
      YT_RECS_OWNER_PORT: String(port),
      TEST_LIBRARY: join(folder, 'library.sqlite'),
      TEST_OWNER_KEY: key,
    },
  })
  await expect
    .poll(
      () =>
        fetch(home).then(
          (r) => r.ok,
          () => false,
        ),
      { timeout: 15000 },
    )
    .toBe(true)
}
async function stop() {
  if (!server || server.exitCode !== null) return
  const exited = once(server, 'exit')
  server.kill()
  await exited
}
test.beforeEach(async ({ baseURL }) => {
  folder = await mkdtemp(join(tmpdir(), 'media-recs-'))
  await start(baseURL, 'first-key')
})
test.afterEach(async () => {
  await stop()
  await rm(folder, { recursive: true })
})

const library = (page) => page.getByRole('banner')
const keyField = (page) => page.getByLabel('Owner key')
const stored = (page) =>
  page.evaluate(() => [localStorage.getItem('media-recs-owner'), sessionStorage.getItem('owner')])
async function signIn(page, { remember, key = 'first-key' }) {
  await page.goto(home + '/')
  await keyField(page).fill(key)
  if (remember) await page.getByLabel('Remember this browser').check()
  await page.getByRole('button', { name: 'Open library' }).click()
  await expect(library(page)).toBeVisible()
}

test('a remembered browser opens new tabs and survives a restart until it is locked', async ({
  page,
  context,
  baseURL,
}) => {
  const urls = []
  context.on('request', (r) => urls.push(r.url()))
  await signIn(page, { remember: true })
  const [token, session] = await stored(page)
  expect(token).toMatch(/^media-owner\./)
  // The startup key never outlives its tab, and here it is not kept at all.
  expect(session).toBeNull()

  await stop()
  await start(baseURL, 'second-key')
  await page.reload()
  await expect(library(page)).toBeVisible()
  const second = await context.newPage()
  await second.goto(home + '/#/media/book')
  await expect(second.locator('h1')).toHaveText('Books')

  await page.getByRole('button', { name: 'Library tools' }).click()
  const section = page.getByRole('region', { name: 'Remembered browsers' })
  await expect(section).toContainText('This browser')

  await page.getByLabel('Lock library').click()
  for (const tab of [page, second]) {
    await expect(keyField(tab)).toHaveValue('')
    await expect(keyField(tab)).toBeEnabled()
    expect(await stored(tab)).toEqual([null, null])
    await expect(tab.getByRole('alert')).toHaveCount(0)
  }
  const reply = await fetch(home + '/library', { headers: { Authorization: 'Bearer ' + token } })
  expect(reply.status).toBe(401)
  expect(urls.filter((url) => url.includes(token) || url.includes('first-key'))).toEqual([])
})

test('without the option each tab asks for the key, and lock ends every tab', async ({
  page,
  context,
}) => {
  await expect
    .poll(async () => {
      await page.goto(home + '/')
      return page.getByLabel('Remember this browser').isChecked()
    })
    .toBe(false)
  await signIn(page, { remember: false })
  expect(await stored(page)).toEqual([null, 'first-key'])
  const second = await context.newPage()
  await second.goto(home + '/')
  await expect(keyField(second)).toBeVisible()
  await signIn(second, { remember: false })
  await page.getByLabel('Lock library').click()
  await expect(keyField(page)).toHaveValue('')
  await expect(keyField(second)).toHaveValue('')
  expect(await stored(second)).toEqual([null, null])
})

test('a revoked browser says why it asks again', async ({ page, browser }) => {
  await signIn(page, { remember: true })
  const other = await (await browser.newContext()).newPage()
  await signIn(other, { remember: false })
  await other.getByRole('button', { name: 'Library tools' }).click()
  other.on('dialog', (dialog) => dialog.accept())
  const section = other.getByRole('region', { name: 'Remembered browsers' })
  await section.getByRole('button', { name: /^Revoke/ }).click()
  await expect(section).toContainText('No remembered browsers.')
  await page.reload()
  await expect(page.getByRole('alert')).toContainText('no longer remembered')
  await expect(keyField(page)).toHaveValue('')
  expect(await stored(page)).toEqual([null, null])
  await other.context().close()
})

test('locking without a server still forgets the key and says it was not revoked', async ({
  page,
}) => {
  await signIn(page, { remember: true })
  // Keep the page itself available for the reload.
  await page.route('**/browsers/current', (route) => route.abort())
  await page.getByLabel('Lock library').click()
  await expect(page.getByRole('alert')).toContainText('did not confirm that it was revoked')
  expect(await stored(page)).toEqual([null, null])
  await page.reload()
  await expect(keyField(page)).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
})

const works = async (token) =>
  (await fetch(home + '/library', { headers: { Authorization: 'Bearer ' + token } })).status === 200

for (const { name, first, closed } of [
  { name: 'the owner key, with the remembered tab closed', first: false, closed: true },
  { name: 'the owner key, with the remembered tab open', first: false, closed: false },
  { name: 'an older remembered key, with the newer tab closed', first: true, closed: true },
  { name: 'an older remembered key, with the newer tab open', first: true, closed: false },
]) {
  test(
    'locking revokes every key of the browser from a tab with ' + name,
    async ({ page, context }) => {
      // Open both forms first, so that the second tab does not find the key of the first.
      const second = await context.newPage()
      await second.goto(home + '/')
      await signIn(page, { remember: first })
      const [older] = await stored(page)
      await second.getByLabel('Owner key').fill('first-key')
      await second.getByLabel('Remember this browser').check()
      await second.getByRole('button', { name: 'Open library' }).click()
      await expect(library(second)).toBeVisible()
      const tokens = (await stored(second))[0].split(' ')
      expect(tokens).toHaveLength(first ? 2 : 1)
      if (first) expect(tokens[1]).toBe(older)
      for (const token of tokens) expect(await works(token)).toBe(true)
      if (closed) await second.close()

      await page.getByLabel('Lock library').click()
      for (const tab of closed ? [page] : [page, second]) {
        await expect(keyField(tab)).toBeEnabled()
        await expect(keyField(tab)).toHaveValue('')
        expect(await stored(tab)).toEqual([null, null])
      }
      await expect(page.getByRole('alert')).toHaveCount(0)
      for (const token of tokens) expect(await works(token)).toBe(false)
    },
  )
}

test('locking also ends a tab that failed to load, but not a key being typed', async ({
  page,
  context,
}) => {
  await signIn(page, { remember: false })
  const [failed, typing] = [await context.newPage(), await context.newPage()]
  await signIn(failed, { remember: false })
  await failed.route('**/library?*', (route) =>
    route.fulfill({ status: 503, json: { detail: 'The library is busy. Try again.' } }),
  )
  await failed.reload()
  await expect(failed.getByRole('alert')).toContainText('busy')
  expect(await stored(failed)).toEqual([null, 'first-key'])
  await typing.goto(home + '/')
  await keyField(typing).fill('first-k')

  await page.getByLabel('Lock library').click()
  await expect(keyField(failed)).toHaveValue('')
  await expect(failed.getByRole('alert')).toHaveCount(0)
  expect(await stored(failed)).toEqual([null, null])
  await failed.unroute('**/library?*')
  await failed.reload()
  await expect(keyField(failed)).toHaveValue('')
  await expect(keyField(typing)).toHaveValue('first-k')
})

for (const [name, submit] of [
  ['double click', (page) => page.getByRole('button', { name: 'Open library' }).dblclick()],
  [
    'double Enter',
    async (page) => {
      await keyField(page).focus()
      await page.keyboard.press('Enter')
      await page.keyboard.press('Enter')
    },
  ],
]) {
  test('a ' + name + ' remembers the browser once', async ({ page }) => {
    let added = 0
    await page.route('**/browsers', async (route) => {
      added++
      await new Promise((resolve) => setTimeout(resolve, 300))
      await route.continue()
    })
    await page.goto(home + '/')
    await keyField(page).fill('first-key')
    await page.getByLabel('Remember this browser').check()
    await submit(page)
    await expect(library(page)).toBeVisible()
    expect(added).toBe(1)
    await page.getByRole('button', { name: 'Library tools' }).click()
    const section = page.getByRole('region', { name: 'Remembered browsers' })
    await expect(section.getByRole('button', { name: /^Revoke/ })).toHaveCount(1)
  })
}

test('a wrong key keeps the focus in the form', async ({ page }) => {
  await page.goto(home + '/')
  await keyField(page).fill('wrong')
  await page.getByLabel('Remember this browser').check()
  await keyField(page).press('Enter')
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(keyField(page)).toBeEnabled()
  await expect(keyField(page)).toBeFocused()
})

test('desktop pairing can remember the browser', async ({ page }) => {
  await page.route('**/pair', (route) => route.fulfill({ json: { key: 'first-key' } }))
  await page.goto(home + '/#/pair')
  await page.getByLabel('Pairing code').fill('0123456789')
  await page.getByLabel('Remember this browser').check()
  await page.getByRole('button', { name: 'Pair browser' }).click()
  await expect(library(page)).toBeVisible()
  const [token, session] = await stored(page)
  expect(token).toMatch(/^media-owner\./)
  expect(session).toBeNull()
})
