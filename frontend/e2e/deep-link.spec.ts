import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Real backend serving the built UI (as the packaged app does), not `vite preview`,
// which has its own history fallback. Synthetic data in a throwaway data dir.
const SEED_AND_SERVE = `
from datetime import UTC, date, datetime
from decimal import Decimal
from fastapi.testclient import TestClient
from foliosimlab.app.cli import main
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar, InstrumentType
from foliosimlab.data.store import MarketStore

app = create_app()
InstrumentMaster(app.state.engine).upsert(Instrument("SYN", "Synthetik Welt", "EUR", InstrumentType.ETF))
client = TestClient(app)
client.put("/api/settings/disclaimer", json={"accepted": True}).raise_for_status()
config = {"instruments": ["SYN"], "start_date": "2020-01-01", "start_capital": "1000",
          "strategy_yaml": "version: 1\\nkind: passive\\ninstrument: SYN\\n"}
created = client.post("/api/portfolios", json={"name": "Synthetisches Depot", "config": config})
print("portfolio=" + created.raise_for_status().json()["portfolio_id"], flush=True)
# Digits-only instrument id (#219) with one simulated order, so it has an explanation.
InstrumentMaster(app.state.engine).upsert(Instrument("840400", "Synthetik Ziffern", "EUR", InstrumentType.ETF))
MarketStore(app.state.data_dir).write_bars(
    [Bar("840400", date(2020, m, 1), Decimal("10"), None, None, "t", f"t:{m}") for m in (1, 2)],
    datetime(2024, 1, 1, tzinfo=UTC))
config = {"instruments": ["840400"], "start_date": "2020-01-01", "start_capital": "1000",
          "strategy_yaml": "version: 1\\nkind: passive\\ninstrument: '840400'\\n"}
digits = client.post("/api/portfolios", json={"name": "Ziffern Depot", "config": config})
pid = digits.raise_for_status().json()["portfolio_id"]
client.post(f"/api/portfolios/{pid}/advance", json={}).raise_for_status()
print("digits=" + pid, flush=True)
raise SystemExit(main(["serve", "--static-dir", "../frontend/dist"]))
`

let server: ChildProcess
let dataDir: string
let base = ''
let id = ''
let digitsId = ''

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
      digitsId = /digits=(\S+)/.exec(out)?.[1] ?? ''
      base = /FolioSimLab: (http:\/\/127\.0\.0\.1:\d+)\//.exec(out)?.[1] ?? ''
      // uvicorn logs this once it accepts connections.
      if (id && digitsId && base && out.includes('Uvicorn running')) resolve()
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

// This spec talks to the backend it started itself; see e2e/test.ts.
test.beforeEach(({ context }) => context.route(`${base}/api/**`, (route) => route.continue()))

for (const width of [1440, 390]) {
  test(`open and reload a detail page URL (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const response = await page.goto(`${base}/depots/${id}`)
    expect(response!.status()).toBe(200)
    const heading = page.getByRole('heading', { name: 'Synthetisches Depot' })
    await expect(heading).toBeVisible()
    expect((await page.reload())!.status()).toBe(200)
    await expect(heading).toBeVisible()
    await page.getByRole('tab', { name: 'Positionen' }).click()
    await expect(page.getByRole('heading', { name: 'Positionen' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: shotPath(`detail-reload-${width}.png`), fullPage: true })
  })
}

test('other views open directly, unknown API paths stay 404', async ({ page, request }) => {
  for (const path of ['/depots', '/daten', '/forschung', '/wissen', '/vergleich', '/einstellungen']) {
    expect((await page.goto(`${base}${path}`))!.status(), path).toBe(200)
    await expect(page.getByRole('navigation'), path).toBeVisible()
    await expect(page.locator('main h1, main h2').first(), path).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Seite nicht gefunden' }), path).toHaveCount(0)
  }
  const api = await request.get(`${base}/api/does-not-exist`)
  expect(api.status()).toBe(404)
  expect(await api.json()).toEqual({ detail: 'Not Found' })
})

for (const width of [1440, 390]) {
  test(`unknown address shows "page not found" with a link home (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    for (const path of ['/gibt-es-nicht', `/depots/${id}/gibt/es/nicht`]) {
      expect((await page.goto(`${base}${path}`))!.status(), path).toBe(200)
      await expect(page.getByRole('heading', { name: 'Seite nicht gefunden' }), path).toBeVisible()
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: shotPath(`not-found-${width}.png`), fullPage: true })
    await page.getByRole('link', { name: 'Zur Übersicht' }).click()
    await expect(page).toHaveURL(`${base}/`)
    await expect(page.getByRole('heading', { name: 'Übersicht', level: 1 })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Seite nicht gefunden' })).toHaveCount(0)
  })
}

for (const width of [1440, 390]) {
  test(`explanation shows a digits-only instrument id unchanged (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    // The server's catch-up run at start can slow the first page load well past ten seconds.
    test.setTimeout(90_000)
    await page.goto(`${base}/depots/${digitsId}`)
    await expect(page.getByText('Wird geladen…')).toHaveCount(0, { timeout: 60_000 })
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    const proposal = page.getByRole('article').filter({ hasText: '· Vorschlag ·' })
    await proposal.getByRole('button', { name: 'Erklärung anzeigen' }).click()
    const box = proposal.getByTestId('explanation')
    await expect(box).toContainText('840400')
    await expect(box).not.toContainText('840.400')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await box.screenshot({ path: shotPath(`explanation-digits-id-${width}.png`) })
  })
}
