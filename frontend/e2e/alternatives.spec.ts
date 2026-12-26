import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import { shotPath } from './screenshot'

const days = ['2025-01-02', '2025-01-03', '2025-01-06', '2025-01-07']
const series = (values: string[], net: string[]) => days.map((day, i) => ({ day, value: values[i], net_liquidation_value: net[i] }))
const alt = { keep: 'keep', switch: 'switch:msci-world@1', rebalance: 'rebalance', hybrid: 'hybrid:msci-world@1' }
const shadow = (kind: 'keep' | 'switch' | 'rebalance' | 'hybrid', difference: string, value: string, net: string, verdict: string) => ({
  shadow_id: kind, alternative: alt[kind], kind, benchmark: kind === 'switch' || kind === 'hybrid' ? 'msci-world@1' : null,
  in_sample_until: kind === 'rebalance' ? '2025-01-06' : null,
  decided: kind === 'keep' || kind === 'switch' ? null : kind === 'rebalance',
  last_day: '2025-01-07', status: 'ok', verdict, basis: 'net', difference, value, net_liquidation_value: net, fees: '2.00', taxes: '157.81',
  series: kind === 'keep' ? series(['3000', '3010', '3030', '3050'], ['2841.19', '2850', '2870', '2889']) : kind === 'switch' ? series(['2840.19', '2860', '2900', '2940'], ['2839.57', '2858', '2896', '2934']) : series(['3000', '3020', '3040', '3060'], ['2841.19', '2860', '2880', '2900']),
})

for (const width of [1440, 390]) {
  test(`alternatives of a real depot at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    let created = false
    let posted: unknown
    await page.route('**/api/**', async route => {
      const request = route.request()
      const path = new URL(request.url()).pathname
      if (path === '/api/portfolios/p/alternatives' && request.method() === 'POST') {
        created = true
        posted = request.postDataJSON()
        return route.fulfill({ status: 201, json: { shadows: [] } })
      }
      const compared = created
        ? { portfolio_id: 'p', takeover: '2025-01-02', as_of: '2025-01-07', limit: 4, available: [], depot: { value: '3050', net_liquidation_value: '2889', fees: '0', taxes: '0', series: series(['3000', '3010', '3030', '3050'], ['2841.19', '2850', '2870', '2889']) }, alternatives: [shadow('keep', '0.00', '3050', '2889', 'equal'), shadow('switch', '45.00', '2940', '2934', 'better'), shadow('rebalance', '11.00', '3060', '2900', 'better'), shadow('hybrid', '-30.00', '3000', '2859', 'worse')] }
        : { portfolio_id: 'p', takeover: '2025-01-02', as_of: null, limit: 4, available: ['keep', 'switch:msci-world@1', 'rebalance', 'hybrid:msci-world@1'], depot: null, alternatives: [] }
      const responses: Record<string, unknown> = {
        '/api/settings/language': { language: 'de' },
        '/api/settings/disclaimer': { accepted: true },
        '/api/settings/onboarding': { status: 'done', step: 'welcome' },
        '/api/settings/theme': { theme: 'light' },
        '/api/data/status': { instruments: [] },
        '/api/data/update': { state: 'idle', total: 0, done: 0, errors: [] },
        '/api/instruments': [],
        '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetisches Depot', kind: 'real', archived: false, config: { start_date: '2025-01-02', strategy: { kind: 'hold' } }, last_day: '2025-01-07', total_value: '3050', unpriced_positions: 0 }],
        '/api/portfolios/p/alternatives': compared,
        '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2025-01-07', value: '3050', flags: [] }], series: [] },
        '/api/portfolios/p/holdings': [],
        '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [] },
        '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
        '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
        '/api/portfolios/p/journal': [],
        '/api/portfolios/p/decisions': [],
      }
      return route.fulfill({ status: path in responses ? 200 : 404, json: responses[path] ?? {} })
    })
    await page.goto('/depots/p')
    const panel = page.getByTestId('alternatives')
    await expect(panel.getByRole('heading', { name: 'Vergleich mit Alternativen' })).toBeVisible()
    await page.screenshot({ path: shotPath(`alternatives-empty-${width}.png`), fullPage: true })
    await panel.getByRole('button', { name: 'Alternativen mitlaufen lassen' }).click()
    await expect.poll(() => posted).toEqual({ alternatives: [{ kind: 'keep' }, { kind: 'switch', benchmark: 'msci-world' }, { kind: 'rebalance' }, { kind: 'hybrid', benchmark: 'msci-world' }] })
    await expect(panel.getByTestId('alternative-switch')).toContainText('Alles in Welt-ETF (MSCI World) umschichten')
    await expect(panel.getByTestId('alternative-switch')).toContainText('+45,00')
    const sentences = panel.getByTestId('alternative-sentence')
    await expect(sentences).toHaveCount(4)
    await expect(sentences.nth(1)).toContainText('hätte seit dem 02.01.2025 nach Steuern und Gebühren 45,00 € mehr ergeben als dein Depot')
    await expect(sentences.nth(0)).toContainText('gleichauf mit deinem Depot')
    await expect(panel.getByTestId('alternative-hybrid').getByTestId('alternative-undecided')).toHaveText('Noch keine eigene Entscheidung')
    await expect(sentences.nth(3)).toContainText('Die Strategie hat noch nichts entschieden.')
    await expect(panel.getByTestId('alternative-rebalance').getByTestId('alternative-undecided')).toHaveCount(0)
    await expect(panel.getByTestId('alternative-rebalance')).toContainText('Rebalancing auf Zielgewichte')
    await expect(panel.getByTestId('alternative-rebalance').getByTestId('alternative-sample')).toContainText('bis 06.01.2025 im Nachhinein gewählt (in-sample), danach out-of-sample')
    await expect(panel.getByTestId('alternative-hybrid').getByTestId('alternative-sample')).toContainText('ab der Übernahme out-of-sample')
    await expect(panel.getByTestId('alternative-keep').getByTestId('alternative-sample')).toHaveCount(0)
    await expect(panel.locator('canvas, svg').first()).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const box = await panel.getByRole('img').boundingBox()
    expect(box!.width).toBeGreaterThan(width * 0.6)
    expect(box!.x + box!.width).toBeLessThanOrEqual(width)
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`alternatives-${width}.png`), fullPage: true })
  })
}
