import { expect, test } from './test'
import { withdrawalReport as report } from './fixtures/withdrawal-report'
import { shotPath } from './screenshot'

async function open(page: import('@playwright/test').Page, withdrawals: unknown) {
  const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2025-01-03', total_value: '700.00', unpriced_positions: 0 }
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true }, '/api/portfolios': [portfolio], '/api/data/status': { instruments: [] },
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] }, '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': [], '/api/portfolios/p/withdrawals': withdrawals,
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
  await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Analyse' }).click()
}
test('synthetic withdrawal report adds up', () => {
  const cents = (v: string) => Math.round(Number(v) * 100)
  const money = ['gross', 'net', 'proceeds', 'realised_gain', 'fees', 'tax_total'] as const
  for (const k of money) expect(cents(report.total[k]!), k).toBe(report.years.reduce((n, y) => n + cents(y[k]!), 0))
  for (const k of ['kapest', 'soli', 'kist'] as const)
    expect(cents(report.total.taxes[k]!), k).toBe(report.years.reduce((n, y) => n + cents(y.taxes[k]!), 0))
  for (const r of [...report.years, report.total]) {
    expect(cents(r.tax_total!)).toBe(cents(r.taxes.kapest!) + cents(r.taxes.soli!) + cents(r.taxes.kist!))
    expect(cents(r.net!), `net ${r.year}`).toBe(cents(r.gross!) - cents(r.tax_total!))
    expect(cents(r.gross!)).toBe(cents(r.net!) + cents(r.fees!) + cents(r.tax_total!))
  }
  for (const y of report.years)
    expect(y.rate).toBe((cents(y.net!) / cents(y.start_value!)).toFixed(4))
})
for (const width of [1440, 390]) {
  test(`withdrawal report at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await open(page, report)
    const panel = page.getByTestId('withdrawals')
    await expect(panel.getByRole('heading', { name: 'Entnahmen je Jahr' })).toBeVisible()
    await expect(panel).toContainText('keine Anlageberatung')
    const y24 = panel.getByTestId('withdrawal-2024')
    await expect(y24).toContainText('3.472,50')
    await expect(y24).toContainText('69,45')
    await expect(panel.getByTestId('withdrawal-total')).toContainText('Gesamt')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const box = await panel.locator('.table-wrap').evaluate(n => { const r = n.getBoundingClientRect(); return { left: r.left, right: r.right } })
    expect(box.left).toBeGreaterThanOrEqual(0)
    expect(box.right).toBeLessThanOrEqual(width)
    await panel.screenshot({ path: shotPath(`withdrawals-${width}.png`) })
  })
}
test('withdrawal report empty state without a plan', async ({ page }) => {
  await open(page, { portfolio_id: 'p', has_plan: false, years: [], total: null, flags: [] })
  const panel = page.getByTestId('withdrawals')
  await expect(panel).toContainText('keinen Entnahmeplan')
  await expect(panel.locator('table')).toHaveCount(0)
})
test('withdrawal report empty state with a plan but no withdrawal yet', async ({ page }) => {
  await open(page, { portfolio_id: 'p', has_plan: true, years: [], total: null, flags: [] })
  await expect(page.getByTestId('withdrawals')).toContainText('noch nichts entnommen')
})
