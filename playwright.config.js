import { defineConfig } from '@playwright/test'

const browsers = [
  { name: 'chromium', port: 18793 },
  { name: 'firefox', port: 18794 },
  // Contrast differs by theme, so repeat the accessibility checks in the dark one.
  { name: 'chromium-dark', port: 18795 },
]
const baseURL = (port) => 'http://127.0.0.1:' + port

export default defineConfig({
  testDir: 'browser',
  workers: 1,
  webServer: browsers.map(({ port }) => ({
    command: 'python -m browser.server',
    url: baseURL(port),
    env: { YT_RECS_OWNER_PORT: String(port) },
  })),
  projects: browsers.map(({ name, port }) => ({
    name,
    use: {
      browserName: name.split('-')[0],
      baseURL: baseURL(port),
      ...(name === 'chromium-dark' ? { colorScheme: 'dark' } : {}),
      ...(name.startsWith('chromium')
        ? { launchOptions: { executablePath: process.env.CHROMIUM_PATH } }
        : {}),
    },
    ...(name === 'chromium-dark'
      ? { testMatch: ['**/accessibility.spec.js', '**/feedback.spec.js'] }
      : {}),
    ...(name === 'firefox'
      ? {
          testMatch: [
            '**/accessibility.spec.js',
            '**/feedback.spec.js',
            '**/layout.spec.js',
            '**/media-filters.spec.js',
            '**/item-detail.spec.js',
            '**/owner.spec.js',
            '**/remember.spec.js',
            '**/companion.spec.js',
            '**/z-organize.spec.js',
            '**/zzzz-media.spec.js',
            '**/zzzzz-tmdb.spec.js',
          ],
        }
      : {}),
  })),
})
