import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// "Echte Buchung erfassen" on a real depot (#360). Mocked API with synthetic data; the backend
// contract (replay, taxes, reversals) is covered by backend/tests/test_real_booking.py.
const instrument = { instrument_id: 'SYN1', name: 'Synthetik ETF', isin: 'DE000SYNTH03', currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2024-01-02', last_bar: '2024-06-28', staleness_days: 0 }
const row = (sequence: number, type: string, payload: Record<string, unknown>, extra: Record<string, unknown> = {}) => ({
  sequence, event_time: '2024-06-27T00:00:00+00:00', type, payload, causation_id: null, origin: null, reversed_by: null, reversible: false, savings_plan_execution: false, ...extra,
})

async function setup(page: Page, kind: 'real' | 'simulation', sent: Record<string, unknown>[], refusal?: string) {
  const journal = [
    row(1, 'TransferIn', { instrument_id: 'SYN1', quantity: '10' }),
    row(2, 'DividendPaid', { instrument_id: 'SYN1', gross: { amount: '5.00', currency: 'EUR' }, withholding: { amount: '0.00', currency: 'EUR' }, net: { amount: '5.00', currency: 'EUR' } }, { origin: 'estimate', reversed_by: 5 }),
    row(3, 'TaxPaid', { amount: { amount: '1.32', currency: 'EUR' }, kind: 'kapest' }, { origin: 'estimate' }),
    row(4, 'DividendPaid', { instrument_id: 'SYN1', gross: { amount: '6.00', currency: 'EUR' }, withholding: { amount: '0.90', currency: 'EUR' }, net: { amount: '5.10', currency: 'EUR' }, vorab_year: 2023 }, { origin: 'real', reversible: true }),
    row(5, 'Reversal', { reverses: 2 }, { origin: 'real' }),
    row(6, 'Buy', { instrument_id: 'SYN1', quantity: '2', price: '31.00', currency: 'EUR' }, { origin: 'real', savings_plan_execution: true, reversible: true, causation_id: 'real:savings_plan' }),
  ]
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    const depot = { portfolio_id: 'r', name: 'Mein Depot', kind, archived: false, config: { strategy: { kind: 'passive' }, start_date: '2024-01-02', instruments: ['SYN1'] }, last_day: '2024-06-28', total_value: '1000.00', unpriced_positions: 0, cash: {}, positions: [] }
    if (path === '/api/portfolios/r/real-bookings' && req.method() === 'POST') {
      sent.push(req.postDataJSON())
      return refusal ? json({ detail: refusal }, 422) : json({ sequences: [7], reversed: [2], estimated_taxes: 0 }, 201)
    }
    if (path === '/api/portfolios/r') return json(depot)
    if (path === '/api/portfolios') return json([depot])
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/data/status': { instruments: [instrument], fx: [], fx_attribution: '', as_of: '2024-06-28' },
      '/api/portfolios/r/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/r/holdings': [], '/api/portfolios/r/journal': kind === 'real' ? journal : journal.map((e) => ({ ...e, origin: null, reversible: false })), '/api/portfolios/r/decisions': [],
      '/api/portfolios/r/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/r/savings-plans': { versions: [], current: null },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)
const openJournal = async (page: Page) => {
  await page.goto('/depots/r')
  await page.getByRole('tab', { name: 'Journal' }).click()
}

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`the journal marks real and estimated bookings, a reversal shows both at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await setup(page, 'real', [])
    await openJournal(page)
    const rows = page.getByTestId('journal-row')
    await expect(rows).toHaveCount(6)
    await expect(rows.nth(1).getByTestId('origin-estimate')).toHaveText('geschätzt')
    await expect(rows.nth(1).getByTestId('journal-reversed')).toHaveText('Storniert durch Buchung Nr. 5')
    await expect(rows.nth(3).getByTestId('origin-real')).toHaveText('echt')
    await expect(rows.nth(3)).toContainText('In der Vorabpauschale berücksichtigt für')
    await expect(rows.nth(3).getByText('2023', { exact: true })).toBeVisible() // a year, not "2.023"
    await expect(rows.nth(4)).toContainText('Stornierung')
    await expect(rows.nth(5)).toContainText('Sparplan-Ausführung')
    await expect(rows.nth(0).getByTestId('origin-real')).toHaveCount(0) // the take-over is the user's own figure
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-1-journal.png`), fullPage: true })
  })

  test(`recording a real dividend sends the entered figures at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const sent: Record<string, unknown>[] = []
    await setup(page, 'real', sent)
    await openJournal(page)
    await page.getByTestId('real-booking-open').click()
    const form = page.getByTestId('real-booking-form')
    await form.getByTestId('real-kind').selectOption('dividend')
    await form.getByTestId('real-day').fill('2024-06-27')
    await form.getByTestId('real-instrument').selectOption('SYN1')
    await form.getByLabel('Dividende brutto').fill('6,00')
    await form.getByLabel('Einbehaltene ausländische Quellensteuer').fill('0,90')
    await form.getByLabel('Kapitalertragsteuer').fill('0,80')
    await form.getByLabel('Solidaritätszuschlag').fill('0,04')
    await form.getByLabel('Kirchensteuer').fill('0')
    await expect(form).toBeVisible()
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-2-form-dividend.png`), fullPage: true })
    const results = await new AxeBuilder({ page }).analyze()
    expect(results.violations).toEqual([])
    await form.getByTestId('real-submit').click()
    await expect(form.getByTestId('real-done')).toContainText('Ersetzte Schätzungen und Korrekturen: 1')
    expect(sent).toEqual([{ kind: 'dividend', day: '2024-06-27', instrument_id: 'SYN1', gross: '6.00', withholding: '0.90', kapest: '0.80', soli: '0.04', kist: '0' }])
  })
}

test('a trade needs its figures, a blank tax is not sent, a refusal is explained', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const sent: Record<string, unknown>[] = []
  await setup(page, 'real', sent, 'real.cash_negative')
  await openJournal(page)
  await page.getByTestId('real-booking-open').click()
  const form = page.getByTestId('real-booking-form')
  await form.getByTestId('real-kind').selectOption('sell')
  await form.getByTestId('real-submit').click()
  await expect(form.getByRole('alert').first()).toBeVisible()
  expect(sent).toEqual([])
  await form.getByTestId('real-day').fill('2024-06-27')
  await form.getByTestId('real-instrument').selectOption('SYN1')
  await form.getByTestId('real-quantity').fill('1,5')
  await form.getByTestId('real-price').fill('35')
  await form.getByTestId('real-kapest').fill('1.234')
  await form.getByTestId('real-submit').click()
  expect(sent).toEqual([]) // three decimals in an amount
  await form.getByTestId('real-kapest').fill('')
  await form.getByTestId('real-submit').click()
  await expect(form.getByTestId('real-error')).toContainText('Cash würde negativ')
  expect(sent).toEqual([{ kind: 'sell', day: '2024-06-27', instrument_id: 'SYN1', quantity: '1.5', price: '35' }])
  await page.screenshot({ path: shotPath('1440-3-refused.png'), fullPage: true })
})

test('a simulation has no booking form', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await setup(page, 'simulation', [])
  await openJournal(page)
  await expect(page.getByTestId('real-booking-open')).toHaveCount(0)
  await expect(page.getByTestId('origin-real')).toHaveCount(0)
})
