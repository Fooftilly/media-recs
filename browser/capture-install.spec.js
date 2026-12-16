import { chromium, test, expect } from '@playwright/test'
import { createHash } from 'node:crypto'
import { resolve } from 'node:path'

test('unpacked Chromium popup can reach only the capture API with its key', async ({
  request,
  baseURL,
}) => {
  const dir = resolve('dist/assets/capture')
  // Chromium derives an unpacked extension ID from the absolute path.
  // There is no background worker from which to discover it.
  const id = createHash('sha256')
    .update(dir)
    .digest('hex')
    .slice(0, 32)
    .replace(/./g, (digit) => String.fromCharCode(97 + parseInt(digit, 16)))
  const context = await chromium.launchPersistentContext('', {
    channel: 'chromium',
    args: ['--disable-extensions-except=' + dir, '--load-extension=' + dir],
  })
  const headers = { Authorization: 'Bearer test-owner' }
  const name = 'Chromium installation'
  try {
    const issue = await request.post('/capture/keys', { headers, data: { name } })
    expect(issue.ok()).toBe(true)
    const { token } = await issue.json()
    const popup = await context.newPage()
    await popup.goto('chrome-extension://' + id + '/popup.html')
    await expect(popup).toHaveTitle('Save to media-recs')
    // Opening the extension in its own tab grants no activeTab access to other tabs.
    // Exercise real extension storage, host permission and the server's Origin check.
    const result = await popup.evaluate(
      async ({ baseURL, token }) => {
        await globalThis.chrome.storage.local.set({ captureKey: token })
        const { captureKey } = await globalThis.chrome.storage.local.get('captureKey')
        const headers = {
          Authorization: 'Bearer ' + captureKey,
          'Content-Type': 'application/json',
        }
        const response = await fetch(baseURL + '/capture/page', {
          method: 'POST',
          headers,
          body: JSON.stringify({
            action: 'preview',
            url: 'https://example.org/extension',
            title: 'Installation fixture',
            media_type: 'article',
          }),
        })
        const owner = await fetch(baseURL + '/items', { method: 'POST', headers, body: '{}' })
        return [response.status, await response.json(), owner.status]
      },
      { baseURL, token },
    )
    expect(result).toEqual([200, { result: 'new' }, 403])
  } finally {
    await context.close()
    const { captures } = await (await request.get('/library', { headers })).json()
    const key = captures.find((item) => item.name === name)
    if (key) await request.delete('/capture/keys/' + key.id, { headers })
  }
})
