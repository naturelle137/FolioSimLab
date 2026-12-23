import AxeBuilder from '@axe-core/playwright'
import { spawn, type ChildProcess } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Synthetic take-over with a dated manual close, carried forward while another instrument trades.
const SEED = `
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from time import sleep
from fastapi.testclient import TestClient
from foliosimlab.app.cli import main
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar, InstrumentType
from foliosimlab.data.store import MarketStore
app = create_app()
master = InstrumentMaster(app.state.engine)
master.upsert(Instrument('SYN', 'Synthetik Welt', 'EUR', InstrumentType.ETF, isin='DE000SYNTH01'))
master.upsert(Instrument('OLD', 'Synthetik Altwert', 'EUR', InstrumentType.EQUITY, isin='DE000SYNTH09'))
store = MarketStore(app.state.data_dir)
now = datetime(2024, 1, 1, tzinfo=UTC)
store.write_bars([Bar('SYN', date(2021, 3, 1) + timedelta(days=n), Decimal('10'), None, None, 't', 't') for n in range(5)], now)
store.write_bars([Bar('OLD', date(2021, 2, 26), Decimal('12'), None, None, 'manual', 'manual')], now)
client = TestClient(app)
client.put('/api/settings/disclaimer', json={'accepted': True}).raise_for_status()
config = {'instruments': ['SYN'], 'start_date': '2021-03-01', 'start_capital': '0',
          'opening_positions': [{'isin': 'DE000SYNTH09', 'quantity': '10', 'avg_cost': '10', 'tradable': False}]}
pid = client.post('/api/portfolios', json={'name': 'Synthetisches Depot', 'config': config}).raise_for_status().json()['portfolio_id']
job = client.post(f'/api/portfolios/{pid}/advance', json={'to': '2021-03-05'}).raise_for_status().json()
while job['state'] == 'running':
    sleep(0.05)
    job = client.get(f"/api/jobs/{job['job_id']}").raise_for_status().json()
assert job['state'] == 'done', job
print('portfolio=' + pid, flush=True)
raise SystemExit(main(['serve', '--static-dir', '../frontend/dist']))
`

let server: ChildProcess
let dataDir: string
let base = ''
let id = ''
test.describe.configure({ mode: 'serial' })
test.beforeAll(async () => {
  test.setTimeout(120_000)
  dataDir = mkdtempSync(join(tmpdir(), 'fsl-depot-'))
  server = spawn('uv', ['run', '--frozen', 'python', '-c', SEED], { cwd: '../backend', env: { ...process.env, FOLIOSIMLAB_DATA_DIR: dataDir }, stdio: ['ignore', 'pipe', 'pipe'] })
  let out = ''
  await new Promise<void>((resolve, reject) => {
    const read = (chunk: Buffer) => {
      out += chunk.toString()
      id = /portfolio=(\S+)/.exec(out)?.[1] ?? ''
      base = /FolioSimLab: (http:\/\/127\.0\.0\.1:\d+)\//.exec(out)?.[1] ?? ''
      if (id && base && out.includes('Uvicorn running')) resolve()
    }
    server.stdout!.on('data', read)
    server.stderr!.on('data', read)
    server.on('error', reject)
    server.on('exit', code => reject(new Error(`server exited ${code}:\n${out}`)))
  })
})
test.afterAll(async () => {
  if (server && server.exitCode === null) {
    const gone = new Promise(resolve => server.once('exit', resolve))
    server.kill()
    await gone
  }
  if (dataDir) rmSync(dataDir, { recursive: true, force: true })
})
test.beforeEach(({ context }) => context.route(`${base}/api/**`, route => route.continue()))
for (const width of [1440, 390]) {
  test(`taken-over depot displays stale manual price at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.goto(`${base}/depots/${id}`)
    await expect(page.getByText('Wird geladen…')).toHaveCount(0, { timeout: 30_000 })
    await page.getByRole('tab', { name: 'Positionen' }).click()
    const row = page.getByRole('row', { name: /Synthetik Altwert/ })
    await expect(row).toBeVisible({ timeout: 30_000 })
    await expect(row).toContainText('DE000SYNTH09')
    await expect(row).toContainText('26.02.2021')
    await expect(row).toContainText('7 Tage alt')
    await expect(row).toContainText('manueller Kurs')
    await expect(row).toContainText('Veraltet')
    await expect(row).toContainText('20,00')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`depot-${width}.png`, 'depot-real-path'), fullPage: true })
  })
}
