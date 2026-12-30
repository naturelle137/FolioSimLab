import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// The API is mocked (synthetic data, golden values of backend/tests/test_comparison.py);
// the backend contract is covered there.

const metrics = (twr: string, fees: string, taxes: string) => ({
  twr, xirr: '3.2050777873', cagr: '3.2050777873', volatility: '3.1', max_drawdown: '0.0500000000', sharpe: '1.2', sortino: null,
  turnover: '0.3788814506', fees, taxes, dividends: '0',
})
const entry = (id: string, name: string, kind: string, strategy: string, rank: number, m: ReturnType<typeof metrics>, final: string, extra = {}) => ({
  kind, id, name, strategy_kind: strategy, status: 'ok', rank, start_value: '9999.00', final_value: final, metrics: m,
  decisions: { total: 4, do_nothing: 2, by_type: [{ kind: 'proposal', outcome: 'executed', count: 1 }, { kind: 'strategy', outcome: 'hold', count: 2 }] },
  crisis: { triggers: 1, by_level: { act: 1 } }, ...extra,
})
const cf = { status: 'ok', fork_date: '2021-04-01', as_of: '2021-05-03', deltas: { final_value: '185.36' } }
const report = {
  period: { start: '2021-03-01', end: '2021-05-03' },
  conditions: { identical: true, differences: [] },
  agents: [
    entry('active', 'Aktiver Anleger', 'portfolio', 'scripted', 4, metrics('0.2813421342', '2.00', '184.36'), '12812.14', { counterfactual: cf, variants: [{}] }),
    entry('passive', 'Passiver Anleger', 'portfolio', 'passive', 1, metrics('1.5000000000', '1.00', '0'), '24997.50',
      { counterfactual: { ...cf, deltas: { final_value: '0.00' } }, variants: [] }),
    { ...entry('cautious', 'Vorsichtiger Anleger', 'portfolio', 'core_satellite', 3, metrics('1.3499849985', '1.00', '0'), '23497.50',
      { counterfactual: { status: 'not_available' }, variants: [] }) },
  ],
  benchmarks: [entry('syn-s@1', 'syn-s', 'benchmark', 'target_weights', 1, metrics('1.5000000000', '1.00', '0'), '24997.50')],
}

async function mockApi(page: Page, posts: unknown[] = []) {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (path) {
      case '/api/settings/disclaimer': return json({ accepted: true })
      case '/api/portfolios': return json([
        { portfolio_id: 'active', name: 'Aktiver Anleger' }, { portfolio_id: 'passive', name: 'Passiver Anleger' },
        { portfolio_id: 'cautious', name: 'Vorsichtiger Anleger' },
      ])
      case '/api/research/benchmarks': return json([{ id: 'syn-s', version: 1 }])
      case '/api/comparison': {
        const body = route.request().postDataJSON()
        posts.push(body)
        if (body.portfolio_ids.includes('bad')) return json({ detail: 'comparison.period_not_covered' }, 422)
        return json({ report, files: body.export ? { html: 'reports/comparison/comparison-2021-03-01-2021-05-03-abc.html' } : null })
      }
      default: return json({}, 404)
    }
  })
}

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`comparison view: form, report, export (${name})`, async ({ page }) => {
    const posts: { portfolio_ids: string[]; benchmarks: unknown[]; export: boolean }[] = []
    await page.setViewportSize({ width, height })
    await mockApi(page, posts)
    await page.goto('/')
    await page.getByRole('link', { name: 'Vergleichsbericht' }).click()
    await expect(page.getByRole('heading', { name: 'Vergleichsbericht', level: 1 })).toBeVisible()

    await page.getByRole('button', { name: 'Bericht erstellen' }).click()
    await expect(page.getByRole('alert')).toHaveText('Bitte mindestens ein Depot wählen.')

    for (const label of ['Aktiver Anleger', 'Passiver Anleger', 'Vorsichtiger Anleger', 'syn-s v1']) await page.getByLabel(label).check()
    await page.getByRole('button', { name: 'Bericht erstellen' }).click()
    const metricsCard = page.getByRole('region', { name: 'Kennzahlen nach Kosten und Steuern' })
    await expect(metricsCard.getByRole('row', { name: /Aktiver Anleger/ })).toContainText('28,13 %')
    await expect(metricsCard.getByRole('row', { name: /syn-s/ })).toContainText('150,00 %')
    const decisions = page.getByRole('region', { name: 'Entscheidungen, Krisenregeln und Varianten' })
    await expect(decisions.getByRole('row', { name: /Aktiver Anleger/ })).toContainText('+185,36')
    await expect(decisions.getByRole('row', { name: /Vorsichtiger Anleger/ })).toContainText('nicht verfügbar')
    await expect(page.getByRole('region', { name: 'Entscheidungen nach Art' }).getByRole('row', { name: /Passiver Anleger.*nichts getan/ })).toBeVisible()
    expect(posts.at(-1)).toMatchObject({ portfolio_ids: ['active', 'passive', 'cautious'], benchmarks: [{ id: 'syn-s', version: 1 }], export: false })

    // Layout: no page overflow, every card inside the viewport, the two buttons side by side or stacked, never overlapping.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    for (const card of await page.locator('section.card').all()) {
      const box = (await card.boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
    }
    const a = (await page.getByRole('button', { name: 'Bericht erstellen' }).boundingBox())!
    const b = (await page.getByRole('button', { name: /exportieren/ }).boundingBox())!
    expect(a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y).toBe(true)
    await page.screenshot({ path: shotPath(`comparison-${width}.png`), fullPage: true })

    await page.getByRole('button', { name: /exportieren/ }).click()
    await expect(page.getByRole('status')).toContainText('reports/comparison/comparison-2021-03-01-2021-05-03-abc.html')
    expect(posts.at(-1)?.export).toBe(true)
  })
}

test('comparison view shows a backend error as a message', async ({ page }) => {
  await mockApi(page)
  await page.route('**/api/portfolios', (r) => r.fulfill({ json: [{ portfolio_id: 'bad', name: 'Kurzes Depot' }] }))
  await page.goto('/vergleich')
  await page.getByLabel('Kurzes Depot').check()
  await page.getByRole('button', { name: 'Bericht erstellen' }).click()
  await expect(page.getByRole('alert')).toHaveText('Der Zeitraum wird nicht von allen Depots abgedeckt.')
})

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`comparison view names alternatives that do not cover the period (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page)
    await page.route('**/api/comparison', (r) => r.fulfill({ json: { files: null, report: {
      ...report,
      left_out: [{ id: 'keep', name: 'Synthetisches Depot – Alternative: Depot beibehalten', first_day: '2021-03-01', last_day: '2021-04-01' }],
    } } }))
    await page.goto('/vergleich')
    await page.getByLabel('Aktiver Anleger').check()
    await page.getByRole('button', { name: 'Bericht erstellen' }).click()
    const note = page.getByRole('note').filter({ hasText: 'Nicht im Bericht' })
    await expect(note.getByRole('listitem')).toHaveText('Synthetisches Depot – Alternative: Depot beibehalten: 01.03.2021 – 01.04.2021')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const box = (await note.boundingBox())!
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    await page.screenshot({ path: shotPath(`comparison-left-out-${width}.png`), fullPage: true })
  })
}
