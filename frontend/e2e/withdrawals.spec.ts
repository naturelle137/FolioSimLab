import { expect, test } from '@playwright/test'

const shots = '../docs/pr-artifacts/agent-9183-170-annual-withdrawal-report-api-mcp-ui'
const row = (year: number | null, v: Record<string, string | null>) => ({
  year, gross: '4000.00', net: '3471.82', proceeds: '4000.00', realised_gain: '2997.80', fees: '1.00',
  taxes: { kapest: '499.70', soli: '27.48', kist: '0.00' }, tax_total: '527.18',
  start_value: '5000.00', end_value: '1600.00', rate: '0.6944', ...v,
})
const report = {
  portfolio_id: 'p', has_plan: true, flags: [],
  years: [row(2024, {}), row(2025, { gross: '1000.00', net: '1000.00', start_value: '1600.00', end_value: '700.00', rate: '0.6250' })],
  total: row(null, { gross: '5000.00', net: '4471.82', proceeds: '5000.00', rate: null, start_value: null, end_value: '700.00' }),
}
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
}
for (const width of [1440, 390]) {
  test(`withdrawal report at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await open(page, report)
    const panel = page.getByTestId('withdrawals')
    await expect(panel.getByRole('heading', { name: 'Entnahmen je Jahr' })).toBeVisible()
    await expect(panel).toContainText('keine Anlageberatung')
    const y24 = panel.getByTestId('withdrawal-2024')
    await expect(y24).toContainText('3.471,82')
    await expect(y24).toContainText('69,44')
    await expect(panel.getByTestId('withdrawal-total')).toContainText('Gesamt')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const box = await panel.locator('.table-wrap').evaluate(n => { const r = n.getBoundingClientRect(); return { left: r.left, right: r.right } })
    expect(box.left).toBeGreaterThanOrEqual(0)
    expect(box.right).toBeLessThanOrEqual(width)
    await panel.screenshot({ path: `${shots}/withdrawals-${width}.png` })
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
