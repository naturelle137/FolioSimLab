import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// The API is mocked (synthetic data); the backend contract is covered by backend/tests/test_research_api.py.

const model = {
  model_id: 'syn-ridge', version: 2, kind: 'ridge', status: 'champion', training_start: '2015-01-01',
  training_end: '2019-12-31', benchmark_id: 'syn-world', feature_set_id: 'syn-features-1', metrics: { ic: '0.0312', hit_rate: '0.5400' },
}
const old = { ...model, version: 1, status: 'retired', metrics: { ic: '0.0100' } }

async function mockApi(page: Page, empty: boolean) {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (path) {
      case '/api/settings/disclaimer': return json({ accepted: true })
      case '/api/research/models': return json(empty ? [] : [old, model])
      case '/api/research/models/syn-ridge/2':
        return json({
          ...model, hyperparameters: { alpha: '0.5' }, code_version: 'v0.4.0-synthetic', artifact_sha256: 'ab'.repeat(32),
          history: [
            { status: 'candidate', gate_results: {}, reason: 'registered', created_at: '2026-11-01T09:00:00+00:00' },
            { status: 'champion', gate_results: { ic_gate: true, drawdown_gate: true }, reason: 'promoted', created_at: '2026-11-02T09:00:00+00:00' },
          ],
        })
      case '/api/research/benchmarks':
        return json(empty ? [] : [{
          id: 'syn-world', version: 1, kind: 'single_instrument', instruments: ['SYN1'], rebalancing: 'cashflow',
          currency: 'EUR', content_hash: 'cd'.repeat(32), registered_at: '2026-10-01T00:00:00+00:00',
        }])
      case '/api/research/reports':
        return json({
          reports: empty ? [] : [{
            file: 'syn-walkforward.json', config_hash: 'abcdef1234567890', benchmark: 'syn-world@1', feature_snapshot_id: 'snap-synthetic-01',
            fold_count: 5, aggregate: { twr: { n: 5, mean: '0.0512', std: '0.0100' }, excess_twr_vs_benchmark: { n: 5, mean: '0.0041', std: '0.0050' } },
          }],
          unreadable: [],
        })
      default: return json({}, 404)
    }
  })
}

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`research view: lists, detail, empty state (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page, false)
    await page.addInitScript(() => localStorage.setItem('foliosimlab.lab.enabled', '1'))
    await page.goto('/')
    await page.getByRole('link', { name: 'Labor' }).click()
    await expect(page.getByRole('heading', { name: 'Forschung', level: 1 })).toBeVisible()
    await expect(page.getByRole('row', { name: /syn-ridge 2/ })).toContainText('Champion')
    await expect(page.getByText('syn-walkforward.json')).toBeVisible()
    await page.getByRole('button', { name: 'Details zu syn-ridge Version 2' }).click()
    const detail = page.getByRole('region', { name: 'Modell syn-ridge, Version 2' })
    await expect(detail).toContainText('drawdown_gate: bestanden')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    for (const card of await page.locator('section.card').all()) {
      const box = (await card.boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
    }
    await page.screenshot({ path: shotPath(`research-${width}.png`), fullPage: true })

    await mockApi(page, true)
    await page.reload()
    await expect(page.getByText('Noch nichts registriert')).toBeVisible()
    await page.screenshot({ path: shotPath(`research-empty-${width}.png`), fullPage: true })
  })
}
