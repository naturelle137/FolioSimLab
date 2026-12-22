import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Start screen (#363): real depots first with the figures of the summary endpoint, simulations
// below and labelled. Mocked API, synthetic data.
const real = { portfolio_id: 'r', name: 'Mein Depot', config: { strategy: { kind: 'hold' } }, last_day: '2024-03-05', total_value: '15000.00', unpriced_positions: 0 }
const sim = { portfolio_id: 's', name: 'Simulation Passiv', config: { strategy: { kind: 'passive' } }, last_day: '2024-03-05', total_value: '1600.00', unpriced_positions: 0 }
const summary = {
  portfolio_id: 'r', name: 'Mein Depot', day: '2024-03-05', previous_day: '2024-03-04', value: '15000.00',
  change: '-120.50', change_pct: '-0.008', week_change: '4000.00', week_change_pct: '0.3636', ytd_change: '5000.00', ytd_change_pct: '0.5',
  unrealised: '5000.00', unrealised_pct: '0.5', stale: [{ instrument_id: 'SYN', name: 'Synthetik AG', bar_date: '2024-03-04', age_days: 1 }], unpriced: [],
  next_savings: { status: 'scheduled', date: '2024-04-01', amount: '100.00', paused_until: null }, kind: 'real',
  tax_if_sold: { status: 'ok', fees: '1.00', tax: '1054.74', net_value: '13944.26', estimate: true, notices: ['opening_acquisition_date_unknown'], not_sold: [] },
  allowance: { year: 2024, total: '1000.00', used: '0.00', left: '1000.00', estimate: true },
  dividends: { year: 2024, received_net: '0.00', expected_12m: '1500.00', not_modelled: [] },
}

async function mockApi(page: Page, theme = 'light') {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/settings/theme': { theme },
      '/api/settings/disclaimer': { accepted: true },
      '/api/portfolios': [sim, real],
      '/api/data/status': { instruments: [] },
      '/api/compare': { portfolios: [{ portfolio_id: 's', series: [], metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, split_closed_day_valuations: [] }, { portfolio_id: 'r', series: [], metrics: { twr: '0', xirr: null, max_drawdown: '0' }, split_closed_day_valuations: [] }] },
      '/api/portfolios/r/summary': summary,
      '/api/portfolios/r/decisions': [], '/api/portfolios/s/decisions': [],
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

for (const width of [1440, 390]) {
  test(`real depot first with its figures at ${width}px`, async ({ page }) => {
    await mockApi(page)
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/')
    const realBox = page.getByTestId('real-depots')
    const logo = page.locator('main').getByTestId('brand-logo')
    await expect(logo).toBeVisible()
    expect(await logo.evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0)).toBe(true)
    await expect(realBox.getByRole('heading', { name: 'Echtdepots' })).toBeVisible()
    await expect(realBox.getByTestId('depot-value')).toContainText('15.000,00')
    await expect(realBox).toContainText('-120,50')
    await expect(realBox).toContainText('+4.000,00')
    await expect(realBox).toContainText('+5.000,00')
    await expect(realBox.getByTestId('tax-if-sold')).toContainText('1.054,74')
    await expect(realBox.getByTestId('tax-if-sold')).toContainText('Schätzung')
    await expect(realBox.getByTestId('net-value')).toContainText('13.944,26')
    await expect(realBox.getByTestId('allowance')).toContainText('0,00 € von 1.000,00 € genutzt, 1.000,00 € übrig')
    await expect(realBox.getByTestId('dividends-expected')).toContainText('1.500,00')
    await expect(realBox.getByTestId('dividends-expected')).toContainText('Schätzung')
    await expect(realBox).toContainText('01.04.2024, 100,00')
    await expect(realBox.getByTestId('depot-warnings')).toContainText('Synthetik AG vom 04.03.2024 (1 Tage alt)')
    await expect(realBox.getByTestId('depot-warnings')).toContainText('Kaufdatum übernommener Positionen unbekannt')
    // No simulation line for a taken-over depot.
    await expect(realBox).not.toContainText('TWR')
    await expect(realBox).not.toContainText('Letzte Entscheidung')
    // Simulations come below, labelled, and keep their figures.
    const simBox = page.getByTestId('simulations')
    await expect(simBox.getByRole('heading', { name: 'Simulationen' })).toBeVisible()
    await expect(simBox).toContainText('TWR')
    const a = await realBox.boundingBox()
    const b = await simBox.boundingBox()
    expect(a!.y + a!.height).toBeLessThanOrEqual(b!.y)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: shotPath(`start-${width}.png`), fullPage: true })
  })
}

for (const theme of ['light', 'hc-dark']) {
  test(`start screen passes axe in ${theme}`, async ({ page }) => {
    await mockApi(page, theme)
    await page.goto('/')
    await expect(page.getByTestId('real-depots')).toBeVisible()
    await expect.poll(() => page.evaluate(() => document.documentElement.getAttribute('data-theme'))).toBe(theme)
    const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze()
    expect(violations.map(v => `${v.id}: ${v.nodes.map(n => n.target.join(' ')).join(' | ')}`)).toEqual([])
  })
}
