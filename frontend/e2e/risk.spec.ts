import { expect, test } from '@playwright/test'

const shots = '../docs/pr-artifacts/agent-8738-77-concentration-and-currency-risk-per-p'
const risk = {
  status: 'ok', as_of: '2021-06-04', unpriced: [], total: '1000.00',
  top_n: { '1': '0.500000', '3': '1.000000', '5': '1.000000' }, herfindahl: '0.380000',
  currency: { EUR: '0.700000', USD: '0.300000' }, asset_type: { equity: '0.500000', fund: '0.500000' },
  sector: { unknown: '1.000000' }, not_looked_through: ['SYN2', 'SYN3'],
}
for (const width of [1440, 390]) {
  test(`risk panel at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1000.00', unpriced_positions: 0 }
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname
      const responses: Record<string, unknown> = {
        '/api/settings/disclaimer': { accepted: true },
        '/api/portfolios': [portfolio],
        '/api/data/status': { instruments: [] },
        '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
        '/api/portfolios/p/holdings': [],
        '/api/portfolios/p/journal': [],
        '/api/portfolios/p/decisions': [],
        '/api/portfolios/p/risk': risk,
      }
      await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
    })
    await page.goto('/depots/p')
    const panel = page.getByTestId('risk')
    await expect(panel.getByRole('heading', { name: 'Konzentration und Währungsrisiko' })).toBeVisible()
    await expect(panel).toContainText('Größte 1 Positionen')
    await expect(panel).toContainText('0,38')
    await expect(panel.getByRole('cell', { name: 'USD' })).toBeVisible()
    await expect(panel.getByRole('cell', { name: 'unbekannt' })).toBeVisible()
    await expect(panel).toContainText("nicht durchgeschaut: SYN2, SYN3")
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const tables = await panel.locator('.table-wrap').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    expect(tables).toHaveLength(3)
    for (const [i, t] of tables.entries()) {
      expect(t.left).toBeGreaterThanOrEqual(0)
      expect(t.right).toBeLessThanOrEqual(width)
      for (const o of tables.slice(i + 1)) expect(t.right <= o.left + 1 || t.bottom <= o.top + 1).toBe(true)
    }
    await panel.screenshot({ path: `${shots}/risk-${width}.png` })
  })
}

test('risk panel shows incomplete status without numbers', async ({ page }) => {
  const portfolio = { portfolio_id: 'p', name: 'Depot', config: { strategy: { kind: 'passive' } }, last_day: null, total_value: null, unpriced_positions: 1 }
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true }, '/api/portfolios': [portfolio], '/api/data/status': { instruments: [] },
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] }, '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': [],
      '/api/portfolios/p/risk': { status: 'incomplete', as_of: '2021-06-04', unpriced: ['SYN2'] },
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
  await page.goto('/depots/p')
  await expect(page.getByTestId('risk')).toContainText('SYN2')
  await expect(page.getByTestId('risk').locator('table')).toHaveCount(0)
})
