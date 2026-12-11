import { expect, test } from '@playwright/test'

const shots = '../docs/pr-artifacts/agent-8620-14-ui-portfolio-overview-comparison-and-'
for (const width of [1440, 390]) {
  test(`portfolio journey at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/portfolios/p/advance') {
        expect(route.request().postDataJSON()).toEqual({ to: '2021-12-31' })
        return route.fulfill({ json: { job_id: 'j', state: 'running', done_days: 0, total_days: 1 } })
      }
      const responses: Record<string, unknown> = {
        '/api/jobs/j': { job_id: 'j', state: 'done', done_days: 1, total_days: 1 },
        '/api/settings/disclaimer': { accepted: true },
        '/api/portfolios': [portfolio],
        '/api/data/status': { instruments: [{ state: 'stale' }] },
        '/api/portfolios/p/performance': { metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, valuations: [{ day: '2021-06-04', value: '1600', flags: ['vorabpauschale_not_modelled'] }], series: [{ day: '2021-06-04', value: '1' }] },
        '/api/compare': { portfolios: [{ portfolio_id: 'p', series: [{ day: '2021-06-04', value: '1' }] }] },
        '/api/portfolios/p/holdings': [{ instrument_id: 'SYN', quantity: '160', cost: '1500', value: '1600', pnl: '100', weight: '1', price_status: 'ok', lots: [{ id: 1, acquired_at: '2021-01-01T00:00:00Z', quantity: '160', cost: '1500', currency: 'EUR' }] }],
        '/api/portfolios/p/journal': [{ sequence: 1, event_time: '2021-01-01T00:00:00Z', type: 'Deposit', payload: { amount: '1500', instrument: 'SYN' } }, { sequence: 2, event_time: '2021-01-02T00:00:00Z', type: 'Buy', payload: { instrument: 'SYN' } }],
        '/api/portfolios/p/decisions': [{ id: '1', day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: 'strategy.hold', payload: { rationale: 'synthetic', alternatives: [{ action: 'sell', instrument_id: 'SYN', excess: '12.5', reason_key: 'taxable_sell_avoided' }] } }],
      }
      await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
    })
    await page.goto('/')
    await expect(page.getByText('Marktdaten sind unvollständig oder veraltet.')).toBeVisible()
    await expect(page.getByRole('link', { name: 'Synthetisches Depot' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: `${shots}/overview-${width}.png`, fullPage: true })
    await page.getByRole('link', { name: 'Synthetisches Depot' }).click()
    await expect(page.getByRole('heading', { name: 'Positionen' })).toBeVisible()
    await page.locator('details summary').click()
    await expect(page.locator('details li')).toContainText('01.01.2021')
    await page.getByLabel('Bis Datum').fill('2021-12-31')
    await page.getByRole('button', { name: 'Simulation fortsetzen', exact: true }).click()
    await expect(page.getByRole('status')).toContainText('1 von 1')
    await page.getByLabel('Ereignistyp').selectOption('Buy')
    await expect(page.locator('tbody').nth(1).locator('tr')).toHaveCount(1)
    await expect(page.getByText('Vorabpauschale nicht modelliert')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const sections = await page.locator('main section').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (let i = 0; i < sections.length; i++) {
      expect(sections[i].left).toBeGreaterThanOrEqual(0)
      expect(sections[i].right).toBeLessThanOrEqual(width)
      if (i) expect(sections[i].top).toBeGreaterThanOrEqual(sections[i - 1].bottom)
    }
    await expect(page.getByText('Steuerpflichtiger Verkauf vermieden')).toBeVisible()
    await expect(page.locator('pre')).toHaveCount(0)
    await expect(page.getByText('{')).toHaveCount(0)
    await page.screenshot({ path: `${shots}/detail-${width}.png`, fullPage: true })
  })
}
