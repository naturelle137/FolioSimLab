import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import { shotPath } from './screenshot'

const lot = (acquired_on: string | null, quantity: string, cost: string) => ({ acquired_on, quantity, cost })
const base = { portfolio_id: 'p', currency: 'EUR', gross: null, withholding: null, creditable: null, kapest: null, soli: null, church_tax: null, net: null, allowance_used_by: null, allowance_left: null, payout: null, reinvested: null, rule: null, minimum: null, estimate: false, ratio: null, cost_share: null, cash: null, before: [], after: [], new_instrument: null, new_lots: [], reason: null, action: null }
const notices = [
  { ...base, kind: 'dividend', day: '2025-01-03', instrument: 'Beispiel Konzern AG', sequence: 9, gross: '1999.80', withholding: '0.00', creditable: '0.00', kapest: '299.70', soli: '16.48', church_tax: '0.00', net: '1683.62', allowance_used_by: '1000.00', allowance_left: '0.00', payout: '0.00', reinvested: '1683.62', estimate: true },
  { ...base, kind: 'spin_off', day: '2025-01-02', instrument: 'Beispiel Konzern AG', sequence: 7, ratio: '0.5', cost_share: '0.2', before: [lot('2023-01-01', '199.8', '1000.00')], after: [lot('2023-01-01', '199.8', '800.00')], new_instrument: 'Abspaltung AG', new_lots: [lot('2023-01-01', '99.9', '200.00')] },
  { ...base, kind: 'not_modelled', day: '2024-12-20', instrument: 'Beispiel Konzern AG', sequence: 0, reason: 'spin_off_data_incomplete', action: 'spin_off' },
]

for (const width of [1440, 390]) {
  test(`event notices above the positions at ${width}px, dismissable`, async ({ page }) => {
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
        '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetisches Depot', kind: 'real', config: { strategy: { kind: 'hold' } }, last_day: '2025-01-03', total_value: '1200', unpriced_positions: 0 }],
        '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2025-01-03', value: '1200', flags: [] }], series: [], event_notices: notices },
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
    const box = page.getByTestId('event-notices')
    await expect(box.getByTestId('event-notice')).toHaveCount(3)
    await expect(box).toContainText('Brutto: 1.999,80')
    await expect(box).toContainText('Kapitalertragsteuer 299,70')
    await expect(box).toContainText('Netto: 1.683,62')
    await expect(box).toContainText('übrig 2025: 0,00')
    await expect(box).toContainText('Wieder angelegt: 1.683,62')
    await expect(box).toContainText('geschätzt')
    await expect(box).toContainText('Einstand 800,00')
    await expect(box).toContainText('nicht modelliert (Daten unvollständig)')
    await expect(box).not.toContainText('spin_off')
    // above the tabs, so above the positions
    const tabs = await page.getByRole('tablist').boundingBox()
    expect((await box.boundingBox())!.y).toBeLessThan(tabs!.y)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`event-notices-${width}.png`), fullPage: true })
    await box.getByRole('button', { name: /Hinweis zu Beispiel Konzern AG ausblenden/ }).first().click()
    await expect(box.getByTestId('event-notice')).toHaveCount(2)
    await page.reload()
    await expect(page.getByTestId('event-notices').getByTestId('event-notice')).toHaveCount(2)
  })
}
