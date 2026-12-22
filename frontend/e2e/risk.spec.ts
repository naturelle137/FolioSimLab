import { expect, test } from './test'
import { shotPath } from './screenshot'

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
    await page.getByRole('tab', { name: 'Analyse' }).click()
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
    await panel.screenshot({ path: shotPath(`risk-${width}.png`) })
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
    await page.getByRole('tab', { name: 'Analyse' }).click()
  await expect(page.getByTestId('risk')).toContainText('SYN2')
  await expect(page.getByTestId('risk').locator('table')).toHaveCount(0)
})

const lookThroughRisk = {
  ...risk, look_through: true, not_looked_through: ['SYN3'], inconsistent_holdings: [],
  currency: { EUR: '0.180000', GBP: '0.200000', USD: '0.440000', unknown: '0.160000' },
  country: { GB: '0.200000', US: '0.440000', unknown: '0.360000' },
  holdings: [{ instrument_id: 'SYN2', as_of: '2021-01-01', source: 'synthetisch', unknown: '0.100000' }],
}
for (const width of [1440, 390]) {
  test(`look-through toggle at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1000.00', unpriced_positions: 0 }
    const queries: string[] = []
    await page.route('**/api/**', async route => {
      const url = new URL(route.request().url())
      const path = url.pathname
      if (path === '/api/portfolios/p/risk') queries.push(url.search)
      const responses: Record<string, unknown> = {
        '/api/settings/disclaimer': { accepted: true }, '/api/portfolios': [portfolio], '/api/data/status': { instruments: [] },
        '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] }, '/api/portfolios/p/holdings': [],
        '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': [],
        '/api/portfolios/p/risk': url.searchParams.get('look_through') === 'true' ? lookThroughRisk : risk,
      }
      await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
    })
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Analyse' }).click()
    const panel = page.getByTestId('risk')
    await expect(panel).toContainText('nicht durchgeschaut: SYN2, SYN3')
    await expect(panel.locator('table')).toHaveCount(3)
    await panel.getByTestId('look-through').check()
    await expect(panel.locator('table')).toHaveCount(4)
    expect(queries.at(-1)).toBe('?look_through=true')
    await expect(panel.getByRole('cell', { name: 'GB', exact: true })).toBeVisible()
    await expect(panel).toContainText('Bestände SYN2: Stand 01.01.2021, Quelle synthetisch, nicht zugeordnet 10')
    await expect(panel).toContainText('diese Fonds bleiben eine Position')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const boxes = await panel.locator('.table-wrap').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (const [i, t] of boxes.entries()) {
      expect(t.left).toBeGreaterThanOrEqual(0)
      expect(t.right).toBeLessThanOrEqual(width)
      for (const o of boxes.slice(i + 1)) expect(t.right <= o.left + 1 || t.bottom <= o.top + 1).toBe(true)
    }
    await panel.screenshot({ path: shotPath(`look-through-${width}.png`) })
    await panel.getByTestId('look-through').uncheck()
    await expect(panel.locator('table')).toHaveCount(3)
  })
}
