import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Accepting a proposal on a real depot opens the real-booking form pre-filled (#393). Mocked API,
// synthetic data; the link to the decision log is covered by backend/tests/test_real_booking.py.
const instrument = { instrument_id: 'SYN1', name: 'Synthetik AG', isin: 'DE000SYNTH03', currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2026-01-02', last_bar: '2026-03-16', staleness_days: 0 }
const crisis = {
  id: 'dec-c', kind: 'crisis_proposal',
  payload: {
    key: 'SYN1', name: 'Synthetik AG', as_of: '2026-03-16', level: 'review', threshold: '0.20', drawdown: '0.2500',
    peak: '150', peak_day: '2026-01-02', price: '112.5', price_day: '2026-03-16', history: [],
    sale: { instrument_id: 'SYN1', name: 'Synthetik AG', quantity: '10', price: '112.5', price_date: '2026-03-16', proceeds: '1125.00', gain: '1025.00', fee: '1.00', tax: '6.33', net: '1117.67', estimated: true },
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
const concentration = {
  id: 'dec-k', kind: 'concentration_proposal',
  payload: {
    key: 'SYN1', name: 'Synthetik AG', as_of: '2026-03-16', weight: '0.75', threshold: '0.20', look_through: null, via: [], not_looked_through: [],
    redirect: { moves: [{ plan_id: 'a', instrument_id: 'SYN1', name: 'Synthetik AG', old_amount: '100', new_amount: '0' }], months_after: 28, months_before: null },
    sale: { name: 'Synthetik AG', quantity: '9.166667', price: '150', price_date: '2026-03-16', proceeds: '1375.00', gain: '100.00', fee: '1.00', tax: '26.38', net: '1347.62', estimated: false },
  },
}
const yearEnd = {
  id: 'dec-y', kind: 'year_end_proposal',
  payload: {
    as_of: '2026-12-22', allowance_before: '1000.00', estimated: false,
    sales: [{ instrument_id: 'SYN1', name: 'Synthetik AG', quantity: '4', price: '25', price_date: '2026-12-22', lots: [{ id: 1, quantity: '4', estimated: false }], gain: '80.00', taxable_gain: '80.00', allowance_used: '80.00', sell_fee: '1.00', buy_fee: '2.00', later_tax_saved: '21.10' }],
  },
}

type Call = { path: string; body: Record<string, unknown> }
async function mock(page: Page, which: 'crisis' | 'opportunity' | 'concentration' | 'year-end', calls: Call[]) {
  const proposal = { crisis, opportunity, concentration, 'year-end': yearEnd }[which]
  let answered: { action: string; reason: string } | null = null
  let booked = false
  const answer = () => ({ status: answered ? answered.action : 'open', proposal, response: answered ? { payload: { reason: answered.reason } } : null })
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    const depot = { portfolio_id: 'p', name: 'Echtdepot', kind: 'real', archived: false, config: { strategy: { kind: 'passive' }, start_date: '2026-01-02', instruments: ['SYN1'] }, last_day: '2026-03-16', total_value: '2000.00', unpriced_positions: 0, cash: {}, positions: [] }
    const mw = which === 'crisis' || which === 'opportunity'
    if (path.endsWith('/response') && req.method() === 'POST') {
      answered = req.postDataJSON() as { action: string; reason: string }
      return json(which === 'year-end' ? answer() : { status: 'open', items: [answer()] })
    }
    if (path === '/api/portfolios/p/real-bookings' && req.method() === 'POST') {
      calls.push({ path, body: req.postDataJSON() as Record<string, unknown> })
      booked = true
      return json({ sequences: [calls.length + 6], reversed: [], estimated_taxes: 0 }, 201)
    }
    const decisions = [
      { id: proposal.id, day: '2026-03-16', kind: proposal.kind, strategy_ref: 'advisory', outcome: 'proposed', reason_key: null, payload: {}, config_version: 1 },
      ...(booked ? [{ id: 'dec-b', day: '2026-03-17', kind: 'proposal_booking', strategy_ref: 'advisory', outcome: 'booked', reason_key: null, payload: { proposal_id: proposal.id, sequences: [7] }, config_version: 1 }] : []),
    ]
    const responses: Record<string, unknown> = {
      '/api/portfolios/p/market-watch': mw ? { status: 'open', items: [answer()] } : { status: 'none', items: [] },
      '/api/portfolios/p/market-watch/evaluate': { status: 'none', items: [] },
      '/api/portfolios/p/concentration': which === 'concentration' ? { status: 'open', items: [answer()] } : { status: 'none', items: [] },
      '/api/portfolios/p/concentration/evaluate': { status: 'none', items: [] },
      '/api/portfolios/p/year-end': which === 'year-end' ? answer() : { status: 'out_of_season' },
      '/api/portfolios/p': depot,
      '/api/portfolios': [depot],
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/data/status': { instruments: [instrument], fx: [], fx_attribution: '', as_of: '2026-03-16' },
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/p/holdings': [], '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': decisions,
      '/api/portfolios/p/savings-plans': { versions: [], current: null },
      '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/compare': { portfolios: [] },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)
const accept = async (page: Page, testid: string) => {
  const card = page.getByTestId(testid)
  await card.getByRole('button', { name: 'Annehmen' }).click()
  await card.getByLabel('Begründung').fill('Ich setze es um')
  await card.getByRole('button', { name: 'Annahme speichern' }).click()
  return card
}

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`accepting the crisis proposal opens the form with the sale; saving links it at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const calls: Call[] = []
    await mock(page, 'crisis', calls)
    await page.goto('/depots/p')
    await accept(page, 'market-watch-crisis_proposal')
    const form = page.getByTestId('real-booking-form')
    await expect(form).toBeVisible()
    await expect(form.getByTestId('real-from-proposal')).toContainText('Verkauf 10 × Synthetik AG zum letzten Schlusskurs 112,50 € vom 16.03.2026')
    await expect(form.getByTestId('real-kind')).toHaveValue('sell')
    await expect(form.getByTestId('real-instrument')).toHaveValue('SYN1')
    await expect(form.getByTestId('real-day')).toHaveValue('2026-03-16') // today lies after the last calculated day
    await expect(form.getByTestId('real-quantity')).toHaveValue('10')
    await expect(form.getByTestId('real-price')).toHaveValue('112,5')
    await expect(form.getByTestId('real-fee')).toHaveValue('1,00')
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-1-prefilled-form.png`), fullPage: true })
    await form.getByTestId('real-price').fill('112,40') // the user edits to the broker's figure
    await form.getByTestId('real-submit').click()
    await expect(form.getByTestId('real-done')).toBeVisible()
    await expect.poll(() => calls.length).toBe(1)
    expect(calls[0]!.body).toEqual({ kind: 'sell', day: '2026-03-16', instrument_id: 'SYN1', quantity: '10', price: '112.40', fee: '1.00', proposal_id: 'dec-c' })
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    await expect(page.getByTestId('proposal-booked')).toContainText('Gebucht als Buchung Nr. 7')
    await page.screenshot({ path: shotPath(`${width}-2-decision-log.png`), fullPage: true })
  })
}

test('cancelling the form keeps the accepted answer and books nothing', async ({ page }) => {
  const calls: Call[] = []
  await mock(page, 'crisis', calls)
  await page.goto('/depots/p')
  await accept(page, 'market-watch-crisis_proposal')
  await page.getByRole('button', { name: 'Schließen' }).click()
  await expect(page.getByTestId('real-booking-form')).toHaveCount(0)
  await expect(page.getByTestId('market-watch-crisis_proposal')).toContainText('Angenommen')
  expect(calls).toEqual([])
})

test('accepting the top-up proposal pre-fills a purchase of one instalment', async ({ page }) => {
  await mock(page, 'opportunity', [])
  await page.goto('/depots/p')
  await accept(page, 'market-watch-opportunity_proposal')
  const form = page.getByTestId('real-booking-form')
  await expect(form.getByTestId('real-kind')).toHaveValue('buy')
  await expect(form.getByTestId('real-quantity')).toHaveValue('0,888888') // 100.00 / 112.5 rounded down
  await expect(form.getByTestId('real-fee')).toHaveValue('5,15')
})

test('accepting the year-end proposal pre-fills the sale, then the re-buy', async ({ page }) => {
  const calls: Call[] = []
  await mock(page, 'year-end', calls)
  await page.goto('/depots/p')
  const card = page.getByTestId('year-end-proposal')
  await card.getByRole('button', { name: 'Annehmen' }).click()
  await card.getByLabel('Begründung').fill('ok')
  await card.getByRole('button', { name: 'Annahme speichern' }).click()
  const form = page.getByTestId('real-booking-form')
  await expect(form.getByTestId('real-kind')).toHaveValue('sell')
  await expect(form.getByTestId('real-quantity')).toHaveValue('4')
  await form.getByTestId('real-submit').click()
  await expect(form.getByTestId('real-from-proposal')).toContainText('Order 2 von 2')
  await expect(form.getByTestId('real-kind')).toHaveValue('buy')
  await expect(form.getByTestId('real-fee')).toHaveValue('2,00')
  await form.getByTestId('real-submit').click()
  await expect.poll(() => calls.map((c) => [c.body.kind, c.body.proposal_id])).toEqual([['sell', 'dec-y'], ['buy', 'dec-y']])
})

test('accepting a concentration proposal with a redirect shows the plan change and books nothing', async ({ page }) => {
  const calls: Call[] = []
  await mock(page, 'concentration', calls)
  await page.goto('/depots/p')
  const card = await accept(page, 'concentration-proposal')
  await expect(page.getByTestId('real-booking-form')).toHaveCount(0)
  await expect(card.getByTestId('concentration-redirect-accepted')).toBeVisible()
  await card.getByTestId('concentration-book-sale').click() // the sale option
  const form = page.getByTestId('real-booking-form')
  await expect(form.getByTestId('real-kind')).toHaveValue('sell')
  await expect(form.getByTestId('real-quantity')).toHaveValue('9,166667')
  expect(calls).toEqual([])
})
