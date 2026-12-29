import { defineConfig } from '@playwright/test'

/** The main paths in the built pages, against the real server and Postgres (e2e/server.mjs). */
export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results/run',
  timeout: 30_000,
  expect: { timeout: 8_000 },
  use: { baseURL: 'http://localhost:8190', locale: 'de-CH', actionTimeout: 8_000, trace: 'retain-on-failure' },
  webServer: { command: 'node e2e/server.mjs', url: 'http://localhost:8190/api/health', timeout: 60_000, gracefulShutdown: { signal: 'SIGTERM', timeout: 5_000 } },
})
