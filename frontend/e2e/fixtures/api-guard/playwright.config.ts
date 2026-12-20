import { defineConfig } from '@playwright/test'

// Cases that must fail; run by e2e/api-guard.spec.ts against the server of the outer run.
export default defineConfig({
  testDir: '.',
  testMatch: '*.case.ts',
  use: { baseURL: `http://127.0.0.1:${process.env.E2E_PORT}` },
})
