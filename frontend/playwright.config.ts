import { execFileSync } from 'node:child_process'
import { defineConfig } from '@playwright/test'

// Every run starts its own preview server on a free port and never reuses one, so it
// tests the build of this checkout. The workers load this file again and inherit the
// variable. `E2E_PORT` set by hand picks the port (the run fails if it is taken).
process.env.E2E_PORT ||= execFileSync(
  process.execPath,
  ['-e', "const s = require('node:net').createServer().listen(0, '127.0.0.1', () => { console.log(s.address().port); s.close() })"],
  { encoding: 'utf8' },
).trim()
const port = process.env.E2E_PORT
const url = `http://127.0.0.1:${port}`

export default defineConfig({
  testDir: 'e2e',
  use: { baseURL: url },
  webServer: {
    command: `pnpm build && pnpm preview --host 127.0.0.1 --port ${port} --strictPort --bypass-lock`,
    url,
    reuseExistingServer: false,
  },
})
