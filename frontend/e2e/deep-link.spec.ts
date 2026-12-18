import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from '@playwright/test'

// Real backend serving the built UI (as the packaged app does), not `vite preview`,
// which has its own history fallback. Synthetic data in a throwaway data dir.
const SHOTS = '../docs/pr-artifacts/agent-9623-202-deep-link'
const SEED_AND_SERVE = `
from fastapi.testclient import TestClient
from foliosimlab.app.cli import main
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import InstrumentType

app = create_app()
InstrumentMaster(app.state.engine).upsert(Instrument("SYN", "Synthetik Welt", "EUR", InstrumentType.ETF))
client = TestClient(app)
client.put("/api/settings/disclaimer", json={"accepted": True}).raise_for_status()
config = {"instruments": ["SYN"], "start_date": "2020-01-01", "start_capital": "1000",
          "strategy_yaml": "version: 1\\nkind: passive\\ninstrument: SYN\\n"}
created = client.post("/api/portfolios", json={"name": "Synthetisches Depot", "config": config})
print("portfolio=" + created.raise_for_status().json()["portfolio_id"], flush=True)
raise SystemExit(main(["serve", "--static-dir", "../frontend/dist"]))
`

let server: ChildProcess
let dataDir: string
let base = ''
let id = ''

test.describe.configure({ mode: 'serial' })

test.beforeAll(async () => {
  test.setTimeout(120_000)
  dataDir = mkdtempSync(join(tmpdir(), 'fsl-deep-link-'))
  server = spawn('uv', ['run', '--frozen', 'python', '-c', SEED_AND_SERVE], {
    cwd: '../backend',
    env: { ...process.env, FOLIOSIMLAB_DATA_DIR: dataDir },
    stdio: ['ignore', 'pipe', 'pipe'],
  })
  let out = ''
  await new Promise<void>((resolve, reject) => {
    const read = (chunk: Buffer) => {
      out += chunk.toString()
      id = /portfolio=(\S+)/.exec(out)?.[1] ?? ''
      base = /FolioSimLab: (http:\/\/127\.0\.0\.1:\d+)\//.exec(out)?.[1] ?? ''
      // uvicorn logs this once it accepts connections.
      if (id && base && out.includes('Uvicorn running')) resolve()
    }
    server.stdout!.on('data', read)
    server.stderr!.on('data', read)
    server.on('error', reject)
    server.on('exit', (code) => reject(new Error(`server exited ${code}:\n${out}`)))
  })
})

test.afterAll(async () => {
  if (server && server.exitCode === null) {
    const gone = new Promise((resolve) => server.once('exit', resolve))
    server.kill()
    await gone
  }
  if (dataDir) rmSync(dataDir, { recursive: true, force: true })
})

for (const width of [1440, 390]) {
  test(`open and reload a detail page URL (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const response = await page.goto(`${base}/depots/${id}`)
    expect(response!.status()).toBe(200)
    const heading = page.getByRole('heading', { name: 'Synthetisches Depot' })
    await expect(heading).toBeVisible()
    expect((await page.reload())!.status()).toBe(200)
    await expect(heading).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Positionen' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: `${SHOTS}/detail-reload-${width}.png`, fullPage: true })
  })
}

test('other views open directly, unknown API paths stay 404', async ({ page, request }) => {
  for (const path of ['/depots', '/daten', '/forschung', '/wissen', '/vergleich', '/einstellungen']) {
    expect((await page.goto(`${base}${path}`))!.status(), path).toBe(200)
    await expect(page.getByRole('navigation'), path).toBeVisible()
  }
  const api = await request.get(`${base}/api/does-not-exist`)
  expect(api.status()).toBe(404)
  expect(await api.json()).toEqual({ detail: 'Not Found' })
})
