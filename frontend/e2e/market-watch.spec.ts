import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Crisis review and opportunity top-up proposals (#379). Mocked, synthetic data; the backend
// contract is covered by backend/tests/test_market_watch.py.
const crisis = {
  id: 'dec-c', kind: 'crisis_proposal',
  payload: {
    key: 'SYN1', name: 'Synthetik AG', as_of: '2026-03-16', level: 'review', threshold: '0.20', drawdown: '0.2500',
    peak: '150', peak_day: '2026-01-02', price: '112.5', price_day: '2026-03-16',
    history: [
      { peak_day: '2024-03-01', trough_day: '2024-09-01', recovered_day: '2025-03-01', depth: '0.2500', months_to_recover: 6 },
      { peak_day: '2023-06-01', trough_day: '2023-07-01', recovered_day: '2023-09-01', depth: '0.2000', months_to_recover: 2 },
    ],
    sale: { name: 'Synthetik AG', quantity: '10', price: '112.5', price_date: '2026-03-16', proceeds: '1125.00', gain: '1025.00', fee: '1.00', tax: '6.33', net: '1117.67', estimated: true },
  },
}
const opportunity = {
  id: 'dec-o', kind: 'opportunity_proposal',
  payload: {
    key: 'SYN1', name: 'Synthetik AG', as_of: '2026-03-16', threshold: '0.15', triggers: ['high_52w'], price: '112.5', price_day: '2026-03-16',
    high_52w: '150', high_52w_day: '2026-01-02', below_high: '0.2500', mean_200d: '124.8125', below_mean: '0.0986',
    amount: '100.00', fee_single: '5.15', fee_plan: '1.50', fee_extra: '3.65',
  },
}

async function mock(page: Page, calls: { path: string; body: unknown }[]) {
  let state: Record<string, unknown> = {
    status: 'open',
    items: [crisis, opportunity].map((proposal) => ({ status: 'open', proposal, response: null })),
  }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    if (path === '/api/portfolios/p/market-watch') return json(state)
    if (path === '/api/portfolios/p/market-watch/dec-c/response') {
      const body = req.postDataJSON() as { action: string; reason: string }
      calls.push({ path, body })
      state = {
        status: 'open',
        items: [
          { status: 'open', proposal: opportunity, response: null },
          { status: body.action, proposal: crisis, response: { payload: { reason: body.reason } } },
        ],
      }
      return json(state)
    }
    const responses: Record<string, unknown> = {
      '/api/portfolios/p/concentration': { status: 'none', items: [] },
      '/api/portfolios/p/concentration/evaluate': { status: 'none', items: [] },
      '/api/portfolios/p/year-end': { status: 'out_of_season' },
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2026-03-16' },
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Echtdepot', config: { strategy: { kind: 'passive' } }, last_day: '2026-03-16', total_value: '2000', unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2026-03-16', value: '2000', flags: [] }], series: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [] },
      '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
      '/api/compare': { portfolios: [] },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}

for (const width of [1440, 390]) {
  test(`crisis review and top-up proposals at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 })
    const calls: { path: string; body: unknown }[] = []
    await mock(page, calls)
    await page.goto('/depots/p')
    const c = page.getByTestId('market-watch-crisis_proposal')
    const o = page.getByTestId('market-watch-opportunity_proposal')
    await expect(c).toContainText('Vorschlag · offen')
    await expect(c).toContainText('25,0 % unter dem Höchststand')
    await expect(c).toContainText('Stufe: Prüfen')
    await expect(c.getByText('6 Monate bis zur Erholung')).toBeHidden()
    await c.getByRole('button', { name: 'Details' }).click()
    await o.getByRole('button', { name: 'Details' }).click()
    await expect(c.getByText('6 Monate bis zur Erholung')).toBeVisible()
    await expect(c).toContainText('Kosten eines Verkaufs jetzt')
    await expect(c).toContainText('Gebühr 1,00 €')
    await expect(c).toContainText('geschätzte Steuer 6,33 €')
    await expect(c).toContainText('Nichts tun')
    await expect(c).toContainText('keine Anlageberatung')
    await expect(o).toContainText('25,0 % unter dem 52-Wochen-Hoch')
    await expect(o).toContainText('einmal 100,00 €')
    await expect(o).toContainText('Einzelorder 5,15 €')
    await expect(o).toContainText('Mehrkosten 3,65 €')
    await expect(o).toContainText('keine Anlageberatung')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    expect((await new AxeBuilder({ page }).include('[data-testid^=market-watch-]').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`market-watch-${width}.png`), fullPage: true })
    await c.getByRole('button', { name: 'Ablehnen' }).click()
    await expect(c.getByRole('button', { name: 'Ablehnung speichern' })).toBeDisabled()
    await c.getByLabel('Begründung').fill('Ich halte')
    await c.getByRole('button', { name: 'Ablehnung speichern' }).click()
    await expect(c).toContainText('Abgelehnt')
    await expect(c).toContainText('Ich halte')
    expect(calls[0].body).toEqual({ action: 'dismissed', reason: 'Ich halte' })
  })
}
