import { expect, test } from './test'
import { shotPath } from './screenshot'

const metric = (value: string, level: string | null) => ({ value, level })
const entry = (id: string, day: string, level: string, previous: string, metrics: Record<string, { value: string; level: string | null }>, action: string | null = null) => ({
  id, day, outcome: level, reason_key: null, config_version: 1, level, previous_level: previous, action, metrics, unavailable: [], benchmark: 'SYN-BM',
})
const crisis = {
  enabled: true, level: 'act',
  history: [
    entry('p:3', '2021-03-04', 'act', 'review', { portfolio_drawdown: metric('0.3', 'act'), benchmark_drawdown: metric('0.28', 'review'), benchmark_volatility: metric('0.45', 'review') }, 'pause_buys'),
    entry('p:2', '2021-02-04', 'review', 'observe', { portfolio_drawdown: metric('0.2', 'review'), benchmark_drawdown: metric('0.15', 'observe') }),
    entry('p:1', '2021-01-20', 'observe', 'none', { portfolio_drawdown: metric('0.1', 'observe') }),
  ],
}

async function mock(page: import('@playwright/test').Page, body: unknown) {
  const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '10000.00', unpriced_positions: 0 }
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true }, '/api/portfolios': [portfolio], '/api/data/status': { instruments: [] },
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] }, '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': [], '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/crisis': body,
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

for (const width of [1440, 390]) {
  test(`crisis badge and history at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await mock(page, crisis)
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Analyse' }).click()
    const panel = page.getByTestId('crisis')
    await expect(panel.getByRole('heading', { name: 'Krisenregeln' })).toBeVisible()
    await expect(page.getByTestId('crisis-level')).toHaveText('Handeln')
    const items = panel.locator('ol.history > li')
    await expect(items).toHaveCount(3)
    await expect(items.first()).toContainText('04.03.2021')
    await expect(items.first()).toContainText('Stufe von Prüfen auf Handeln')
    await expect(items.first()).toContainText('Käufe pausiert')
    await expect(items.first()).toContainText('30')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    // Entries stack without overlap and stay inside the viewport.
    const boxes = await items.evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (const [i, a] of boxes.entries()) {
      expect(a.left).toBeGreaterThanOrEqual(0)
      expect(a.right).toBeLessThanOrEqual(width)
      if (i) expect(boxes[i - 1].bottom).toBeLessThanOrEqual(a.top + 1)
    }
    await panel.screenshot({ path: shotPath(`crisis-${width}.png`) })
  })
}

test('crisis panel hidden without rules, shows empty state when enabled', async ({ page }) => {
  await mock(page, { enabled: false, level: 'none', history: [] })
  await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Analyse' }).click()
  await expect(page.getByRole('heading', { name: 'Krisenregeln' })).toHaveCount(0)
  await expect(page.getByTestId('crisis')).toHaveCount(0)
  await mock(page, { enabled: true, level: 'none', history: [] })
  await page.reload()
  await page.getByRole('tab', { name: 'Analyse' }).click()
  await expect(page.getByTestId('crisis')).toContainText('Noch keine Stufenwechsel')
  await expect(page.getByTestId('crisis-level')).toHaveText('Keine')
})
