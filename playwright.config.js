import { defineConfig } from '@playwright/test'
const baseURL = 'http://127.0.0.1:18793'
export default defineConfig({
  testDir: 'browser',
  workers: 1,
  webServer: {
    command: 'python -m browser.server',
    url: baseURL,
    env: { YT_RECS_OWNER_PORT: '18793' },
  },
  use: { baseURL, launchOptions: { executablePath: process.env.CHROMIUM_PATH } },
})
