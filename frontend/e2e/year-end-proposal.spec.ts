import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Year-end proposal (#366). Mocked, synthetic data; the backend contract is covered by
// backend/tests/test_year_end.py.
const sale = {
  instrument_id: 'SYN1', name: 'Synthetik ETF', price: '120', price_date: '2026-12-22', quantity: '10',
  lots: [{ id: 1, quantity: '6', estimated: true }, { id: 2, quantity: '4', estimated: false }],
  gain: '500', taxable_gain: '350', allowance_used: '350', sell_fee: '1.00', buy_fee: '1.00', later_tax_saved: '92.31',
}
const proposal = { id: 'dec-1', payload: { as_of: '2026-12-22', allowance_before: '350', estimated: true, sales: [sale] } }

async function mock(page: Page, calls: { path: string; body: unknown }[]) {
  let state: Record<string, unknown> = { status: 'needs_allowance', proposal: null, response: null }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    if (path === '/api/portfolios/p/year-end') return json(state)
    if (path === '/api/portfolios/p/year-end/allowance') {
      calls.push({ path, body: req.postDataJSON() })
      state = { status: 'open', proposal, response: null }
      return json(state)
    }
    if (path === '/api/portfolios/p/year-end/dec-1/response') {
      const body = req.postDataJSON() as { action: string; reason: string }
      calls.push({ path, body })
      state = { status: body.action, proposal, response: { payload: { reason: body.reason } } }
      return json(state)
    }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2026-12-22' },
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Echtdepot', config: { strategy: { kind: 'passive' } }, last_day: '2026-12-22', total_value: '1200', unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2026-12-22', value: '1200', flags: [] }], series: [] },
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
  test(`year-end proposal at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 })
    const calls: { path: string; body: unknown }[] = []
    await mock(page, calls)
    await page.goto('/depots/p')
    const card = page.getByTestId('year-end-proposal')
    await card.getByRole('button', { name: 'Details' }).click()
    await expect(card.getByLabel('Anderswo bereits genutzter Pauschbetrag in Euro')).toBeVisible()
    await page.screenshot({ path: shotPath(`ask-${width}.png`), fullPage: true })
    await card.getByLabel('Anderswo bereits genutzter Pauschbetrag in Euro').fill('450,00')
    await card.getByRole('button', { name: 'Vorschlag berechnen' }).click()
    await expect(card).toContainText('Vorschlag · offen')
    await expect(card).toContainText('Nichts tun')
    await expect(card).toContainText('keine Anlageberatung')
    await expect(card).toContainText('§ 20 Abs. 6 EStG')
    await expect(card).toContainText('(geschätzt)')
    expect(calls[0].body).toEqual({ amount: '450.00' })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    expect((await new AxeBuilder({ page }).include('[data-testid=year-end-proposal]').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`open-${width}.png`), fullPage: true })
    await card.getByRole('button', { name: 'Ablehnen' }).click()
    await expect(card.getByRole('button', { name: 'Ablehnung speichern' })).toBeDisabled()
    await card.getByLabel('Begründung').fill('Lieber abwarten')
    await card.getByRole('button', { name: 'Ablehnung speichern' }).click()
    await expect(card).toContainText('Abgelehnt')
    await expect(card).toContainText('Lieber abwarten')
    expect(calls[1].body).toEqual({ action: 'dismissed', reason: 'Lieber abwarten' })
    await page.screenshot({ path: shotPath(`dismissed-${width}.png`), fullPage: true })
  })
}
