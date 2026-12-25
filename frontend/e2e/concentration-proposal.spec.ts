import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Concentration proposal (#378) and watch rules. Mocked, synthetic data; the backend contract is
// covered by backend/tests/test_concentration.py.
const payload = {
  key: 'SYN1', name: 'Synthetik AG', as_of: '2026-12-22', weight: '0.75', threshold: '0.20', look_through: null,
  via: [], not_looked_through: [],
  redirect: {
    moves: [
      { plan_id: '1', instrument_id: 'SYN1', name: 'Synthetik AG', old_amount: '100', new_amount: '0' },
      { plan_id: '2', instrument_id: 'SYN2', name: 'Welt ETF', old_amount: '60', new_amount: '120.00' },
      { plan_id: '3', instrument_id: 'SYN3', name: 'Anleihen ETF', old_amount: '40', new_amount: '80.00' },
    ],
    months_after: 28, months_before: null,
  },
  sale: { name: 'Synthetik AG', quantity: '9.166666666667', price: '150', price_date: '2026-12-22', proceeds: '1375.00', gain: '1283.33', fee: '1.00', tax: '74.46', net: '1299.54', estimated: true },
}
const proposal = { id: 'dec-1', payload }

async function mock(page: Page, calls: { path: string; method: string; body: unknown }[]) {
  let state: Record<string, unknown> = { status: 'open', items: [{ status: 'open', proposal, response: null }] }
  let rules = { year_end: { enabled: true }, concentration: { enabled: true, threshold: '0.20' }, crisis: { enabled: true, threshold: '0.20' }, opportunity: { enabled: true, threshold: '0.15' } }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    if (path === '/api/portfolios/p/concentration') return json(state)
    if (path === '/api/portfolios/p/year-end') return json({ status: 'out_of_season' })
    if (path === '/api/portfolios/p/concentration/dec-1/response') {
      const body = req.postDataJSON() as { action: string; reason: string }
      calls.push({ path, method: req.method(), body })
      state = { status: 'none', items: [{ status: body.action, proposal, response: { payload: { reason: body.reason } } }] }
      return json(state)
    }
    if (path === '/api/settings/watch-rules') {
      if (req.method() === 'PUT') {
        calls.push({ path, method: 'PUT', body: req.postDataJSON() })
        const body = req.postDataJSON() as typeof rules
        rules = { ...rules, ...body }
      }
      return json(rules)
    }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/settings/storage': { data_dir: '/data', portable: false, portable_flag: '' },
      '/api/notifications': { enabled: false, chat_id: '', events: [], depots: null, weekly_weekday: 4, token_set: false, last_result: null, portfolios: [] },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2026-12-22' },
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Echtdepot', config: { strategy: { kind: 'passive' } }, last_day: '2026-12-22', total_value: '2000', unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2026-12-22', value: '2000', flags: [] }], series: [] },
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
  test(`concentration proposal at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 })
    const calls: { path: string; method: string; body: unknown }[] = []
    await mock(page, calls)
    await page.goto('/depots/p')
    const card = page.getByTestId('concentration-proposal')
    await expect(card).toContainText('Vorschlag · offen')
    await expect(card).toContainText('75,0 %')
    await expect(card).toContainText('Umlenken: keine Steuer. Steuer bei Verkauf: geschätzt 74,46 €.')
    await expect(card.getByText('Zweite Option: Verkauf')).toBeHidden()
    await card.getByRole('button', { name: 'Details' }).click()
    await expect(card.getByText('Zweite Option: Verkauf')).toBeVisible()
    await expect(card).toContainText('Sparpläne umlenken')
    await expect(card).toContainText('Welt ETF: 60,00 € → 120,00 € pro Monat')
    await expect(card).toContainText('etwa 28 Monaten')
    await expect(card).toContainText('Zweite Option: Verkauf')
    await expect(card).toContainText('74,46 €')
    await expect(card).toContainText('Nichts tun')
    await expect(card).toContainText('keine Anlageberatung')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    expect((await new AxeBuilder({ page }).include('[data-testid=concentration-proposal]').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`proposal-${width}.png`), fullPage: true })
    await card.getByRole('button', { name: 'Ablehnen' }).click()
    await expect(card.getByRole('button', { name: 'Ablehnung speichern' })).toBeDisabled()
    await card.getByLabel('Begründung').fill('Position bleibt')
    await card.getByRole('button', { name: 'Ablehnung speichern' }).click()
    await expect(card).toContainText('Abgelehnt')
    await expect(card).toContainText('Position bleibt')
    expect(calls[0].body).toEqual({ action: 'dismissed', reason: 'Position bleibt' })
  })

  test(`watch rules in settings at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1000 })
    const calls: { path: string; method: string; body: unknown }[] = []
    await mock(page, calls)
    await page.goto('/einstellungen')
    const card = page.getByTestId('watch-rules')
    await expect(card.getByLabel('Gewichtsschwelle in Prozent')).toHaveValue('20')
    await card.getByLabel('Gewichtsschwelle in Prozent').fill('99')
    await card.getByRole('button', { name: 'Speichern' }).click()
    await expect(card.getByRole('alert')).toContainText('zwischen 5 und 95')
    await card.getByLabel('Gewichtsschwelle in Prozent').fill('25,5')
    await card.getByLabel('Jahresende: ungenutzten Sparer-Pauschbetrag nutzen').uncheck()
    await card.getByRole('button', { name: 'Speichern' }).click()
    await expect(card.getByRole('status')).toBeVisible()
    expect(calls[0].body).toEqual({
      year_end: { enabled: false },
      concentration: { enabled: true, threshold: '0.2550' },
      crisis: { enabled: true, threshold: '0.2000' },
      opportunity: { enabled: true, threshold: '0.1500' },
    })
    expect((await new AxeBuilder({ page }).include('[data-testid=watch-rules]').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`watch-rules-${width}.png`), fullPage: true })
  })
}
