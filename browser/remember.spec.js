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
