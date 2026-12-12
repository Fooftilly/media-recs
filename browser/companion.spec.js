import { test, expect } from '@playwright/test'

test('install from Library tools, pair, save, retry, navigate and revoke', async ({
  page,
  request,
  context,
  baseURL,
}) => {
  await page.goto('/')
  await page.locator('input[type=password]').fill('test-owner')
  await page.getByText('Open library').click()
  await page.getByText('Library tools', { exact: true }).click()
  const section = page.getByRole('region', { name: 'YouTube companion' })
  const link = section.getByRole('link', { name: 'Install userscript' })
  await expect(link).toHaveAttribute('href', '/assets/yt-recs.user.js')
  await section.getByLabel('Browser name').fill('Testing')
  await section.getByText('Create browser key').click()
  const token = await section.getByLabel('Browser key', { exact: true }).inputValue()
  expect(token).toMatch(/^yt-recs\.18793\./)
  await section.getByText('Hide key').click()
  const response = await request.get(await link.getAttribute('href'))
  expect(response.ok()).toBeTruthy()
  expect(response.headers()['content-type']).toContain('javascript')
  const script = await response.text()
  expect(script.startsWith('// ==UserScript==')).toBe(true)
  expect(script).not.toContain(token)
  expect(script).not.toContain('test-owner')

  // Run the exact served script with a userscript manager shim. Only the local
  // test app receives network calls. Do not fetch a live YouTube page.
  const video = await context.newPage()
  await video.route('**/*', (route) =>
    route.fulfill({
      contentType: 'text/html',
      body: '<ytd-watch-flexy video-id="YTtest00001"><ytd-watch-metadata><h1>Test lecture</h1></ytd-watch-metadata></ytd-watch-flexy>',
    }),
  )
  await video.goto('https://www.youtube.com/watch?v=YTtest00001&list=private&t=45')
  let offline = false
  const saves = []
  await video.exposeFunction('sendToOwner', async ({ url, method, headers, data }) => {
    expect(url).toBe(baseURL + '/companion/videos')
    expect(method).toBe('POST')
    expect(headers.Authorization).toBe('Bearer ' + token)
    saves.push(JSON.parse(data))
    if (offline) return null
    const result = await request.post(url, {
      headers: { ...headers, Origin: 'https://www.youtube.com' },
      data,
    })
    return { status: result.status(), responseText: await result.text() }
  })
  await video.evaluate(() => {
    const storage = new Map()
    window.GM_getValue = (key, fallback) => storage.get(key) ?? fallback
    window.GM_setValue = (key, value) => storage.set(key, value)
    window.GM_registerMenuCommand = () => {}
    window.GM_xmlhttpRequest = async ({ url, method, headers, data, onload, onerror }) => {
      const response = await window.sendToOwner({ url, method, headers, data })
      if (response) onload(response)
      else onerror()
    }
    // Inspect the button in the closed shadow root without changing the script.
    const attach = Element.prototype.attachShadow
    Element.prototype.attachShadow = function (options) {
      const root = attach.call(this, options)
      if (this.id === 'yt-recs-companion')
        window.readButton = () => root.querySelector('button').textContent
      return root
    }
  })
  await video.addScriptTag({ content: script })
  const button = video.locator('#yt-recs-companion')
  const message = () => video.evaluate(() => window.readButton())
  const navigate = (url) =>
    video.evaluate((url) => {
      history.pushState({}, '', url)
      document.dispatchEvent(new Event('yt-navigate-finish'))
    }, url)
  await expect(button).toBeVisible()
  expect(saves).toEqual([])
  video.once('dialog', (d) => d.accept(token))
  await button.click()
  await expect.poll(message).toBe('✓ Saved to yt-recs')
  expect(saves).toEqual([{ video_id: 'YTtest00001', title: 'Test lecture' }])
  await button.click()
  await expect.poll(message).toBe('✓ Already saved')
  await navigate('/watch?v=YTtest00001&v=YTtest00002')
  await expect(button).toHaveCount(0)
  await navigate('/shorts/YTtest00002')
  await expect.poll(message).toBe('Save to yt-recs')
  offline = true
  await button.click()
  await expect.poll(message).toContain('Retry')
  offline = false
  await button.click()
  await expect.poll(message).toBe('✓ Saved to yt-recs')
  expect(saves.at(-1)).toEqual({ video_id: 'YTtest00002', title: '' })
  await navigate('/')
  await expect(button).toHaveCount(0)
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.locator('article').filter({ hasText: 'Test lecture' })).toHaveCount(1)
  page.once('dialog', (d) => d.accept())
  await section.getByText('Revoke browser key').click()
  await expect(section.getByText('Revoke browser key')).toHaveCount(0)
  await navigate('/live/YTtest00003')
  await button.click()
  await expect.poll(message).toBe('Reconnect yt-recs')
})
