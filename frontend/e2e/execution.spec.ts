import { expect, test } from './test'

// The decision log names which buy ran as savings plan (#242); synthetic data.
for (const width of [1440, 390]) {
  test(`decision log shows the execution of buys at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const buy = (id: string, execution?: string, amount?: string) => ({ id, day: '2024-01-02', kind: 'proposal', outcome: 'executed', reason_key: null, config_version: 1, payload: { side: 'buy', rationale: 'invest cashflow', execution, amount } })
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname
      const responses: Record<string, unknown> = {
        '/api/settings/disclaimer': { accepted: true },
        '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2024-01-02', total_value: '50038.60', unpriced_positions: 0 }],
        '/api/data/status': { instruments: [] },
        '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
        '/api/compare': { portfolios: [] },
        '/api/portfolios/p/holdings': [],
        '/api/portfolios/p/journal': [],
        // The third record was stored before the fix and has no execution.
        '/api/portfolios/p/decisions': [buy('1', 'savings_plan', '100'), buy('2', 'order', '50000'), buy('3')],
      }
      await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
    })
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    const lines = page.getByTestId('execution')
    await expect(lines).toHaveText(['Ausführung: Sparplan, 100,00 €', 'Ausführung: Einzelorder, 50.000,00 €'])
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}
