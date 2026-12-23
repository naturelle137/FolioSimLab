import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import { shotPath } from './screenshot'

for (const width of [1440, 390]) {
  test(`depot positions and collapsed notices at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname
      const responses: Record<string, unknown> = {
        '/api/settings/language': { language: 'de' },
        '/api/settings/disclaimer': { accepted: true },
        '/api/settings/onboarding': { status: 'done', step: 'welcome' },
        '/api/settings/theme': { theme: 'light' },
        '/api/data/status': { instruments: [] },
        '/api/data/update': { state: 'idle', total: 0, done: 0, errors: [] },
        '/api/instruments': [],
        '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'hold' } }, last_day: '2025-01-03', total_value: '1200', unpriced_positions: 0 }],
        '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2025-01-03', value: '1200', flags: ['price_stale'] }], series: [] },
        '/api/portfolios/p/holdings': [{ instrument_id: 'SYN1', name: 'Beispiel Fonds', isin: 'DE000SYNTH01', quantity: '10', cost: '1000', value: '1200', pnl: '200', gain_percent: '0.2', weight: '1', price: '120', price_date: '2024-12-30', price_age: 4, day_change: '0.05', price_status: 'stale', price_manual: true, lots: [{ id: 1, acquired_at: '2023-01-01', quantity: '10', cost: '1000', currency: 'EUR' }] }],
        '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [] },
        '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
        '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
        '/api/portfolios/p/journal': [],
        '/api/portfolios/p/decisions': [
          { id: 'a', day: '2025-01-01', kind: 'opening', outcome: 'executed', config_version: 1, payload: {} },
          { id: 'b', day: '2025-01-02', kind: 'opening', outcome: 'executed', config_version: 1, payload: {} },
          { id: 'c', day: '2025-01-03', kind: 'strategy', outcome: 'hold', config_version: 1, payload: {} },
        ],
      }
      return route.fulfill({ status: path in responses ? 200 : 404, json: responses[path] ?? {} })
    })
    await page.goto('/depots/p')
    const notices = page.getByTestId('data-notices')
    await expect(notices).not.toHaveAttribute('open', '')
    await page.getByRole('tab', { name: 'Positionen' }).click()
    const row = page.getByRole('row', { name: /Beispiel Fonds/ })
    await expect(row).toContainText('DE000SYNTH01')
    await expect(row).toContainText('30.12.2024')
    await expect(row).toContainText('4 Tage alt am Bewertungstag')
    await expect(row).toContainText('20')
    await expect(row.locator('details')).not.toHaveAttribute('open', '')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const cells = await row.locator('td').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { left: r.left, right: r.right, scroll: n.scrollWidth, width: n.clientWidth } }))
    for (const cell of cells) {
      expect(cell.left).toBeGreaterThanOrEqual(0)
      expect(cell.right).toBeLessThanOrEqual(width)
      expect(cell.scroll).toBeLessThanOrEqual(cell.width + 1)
    }
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`depot-${width}.png`), fullPage: true })
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    const routine = page.locator('details', { hasText: 'Übernahme aus Bestandsdepot: 2' })
    await expect(routine).not.toHaveAttribute('open', '')
    await routine.locator('summary').click()
    await expect(routine.locator('article')).toHaveCount(2)
  })
}
