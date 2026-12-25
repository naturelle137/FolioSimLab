import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Vorabpauschale card of a real depot (#404). Mocked API with synthetic figures; they are the
// hand-computed ones of backend/tests/test_vorabpauschale_forecast.py, which covers the contract.
const fund = (id: string, name: string, over: Record<string, unknown>) => ({
  instrument_id: id, name, reason: null, start_day: '2026-01-02', end_day: '2026-12-22', distributions: '0.00', prorated: false, ...over,
})
const funds = [
  fund('EQ', 'Synthetik Aktien-ETF Welt', { value_start: '10000.00', value_end: '11000.00', basisertrag: '224.00', gain: '1000.00', vorabpauschale: '224.00', teilfreistellung: '0.30', taxable: '156.80', tax: '41.36' }),
  fund('MX', 'Synthetik Mischfonds', { value_start: '5000.00', value_end: '5500.00', basisertrag: '112.00', gain: '500.00', vorabpauschale: '112.00', teilfreistellung: '0.15', taxable: '95.20', tax: '25.11' }),
  { ...fund('LT', 'Synthetik Anleihen-ETF', {}), reason: 'price_history', value_start: null, value_end: null, basisertrag: null, gain: null, vorabpauschale: null, teilfreistellung: null, taxable: null, tax: null },
]
const item = (state: string, over: Record<string, unknown> = {}) => ({
  year: 2026, state, funds, basiszins: '0.0320', basiszins_letter: '2026-01-13', allowance: '1000', vorabpauschale: '336.00',
  tax_allowance: '0.00', tax_no_allowance: '66.47', cash: '50.00', cash_check: 'short', missing: '16.47',
  covered_with_allowance: true, complete: false, upper_estimate: true, estimate_booked: false,
  recorded_amount: null, recorded_day: null, recorded_paid_in: null, ...over,
})

async function setup(page: Page, first: unknown, calls: unknown[], refusal?: string) {
  let items = [first]
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    const depot = () => ({ portfolio_id: 'r', name: 'Mein Depot', kind: 'real', archived: false, vorabpauschale: items, config: { strategy: { kind: 'passive' }, start_date: '2026-03-02', instruments: [] }, last_day: '2027-01-08', total_value: '26500.00', unpriced_positions: 0, cash: {}, positions: [] })
    if (path === '/api/portfolios/r/vorabpauschale/2026' && req.method() === 'POST') {
      calls.push(req.postDataJSON())
      if (refusal) return json({ detail: refusal }, 422)
      items = [item('recorded', { recorded_amount: '42.20', recorded_day: '2027-01-08', recorded_paid_in: '32.20' })]
      return json({ sequences: [7], reversed: [], estimated_taxes: 0 }, 201)
    }
    if (path === '/api/portfolios/r') return json(depot())
    if (path === '/api/portfolios') return json([depot()])
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2027-01-08' },
      '/api/portfolios/r/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/r/holdings': [], '/api/portfolios/r/journal': [], '/api/portfolios/r/decisions': [],
      '/api/portfolios/r/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/r/savings-plans': { versions: [], current: null },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`forecast and cash check at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await setup(page, item('forecast'), [])
    await page.goto('/depots/r')
    const card = page.getByTestId('vorab-2026')
    await expect(card.getByRole('heading', { level: 2 })).toContainText('Vorabpauschale 2026')
    await expect(card).toContainText('Schätzung')
    await expect(card).toContainText('Basiszins 2026: 3,2')
    await expect(card).toContainText('13.01.2026')
    await expect(card.getByTestId('vorab-cash-check')).toContainText('fehlen 16,47')
    await expect(card.getByTestId('vorab-fund-EQ')).toContainText('224,00')
    await expect(card.getByTestId('vorab-fund-LT')).toContainText('Nicht modelliert')
    await expect(card.getByTestId('vorab-upper')).toBeVisible()
    await expect(card.getByTestId('vorab-form')).toHaveCount(0)
    expect(await noOverflow(page)).toBe(true)
    await card.screenshot({ path: shotPath(`${width}-1-vorab-forecast.png`) })
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
  })

  test(`the expected debit is recorded at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const calls: unknown[] = []
    await setup(page, item('expected'), calls)
    await page.goto('/depots/r')
    const card = page.getByTestId('vorab-2026')
    await expect(card).toContainText('erwartet')
    await expect(card.getByTestId('vorab-day')).toHaveValue('2027-01-08')
    await card.getByTestId('vorab-save').click() // no amount
    await expect(card.getByRole('alert')).toBeVisible()
    expect(calls).toEqual([])
    await card.getByTestId('vorab-amount').fill('42,20')
    await expect(card.getByRole('alert')).toHaveCount(0)
    expect(await noOverflow(page)).toBe(true)
    await card.screenshot({ path: shotPath(`${width}-2-vorab-expected.png`) })
    await card.getByTestId('vorab-save').click()
    await expect(card.getByTestId('vorab-recorded')).toContainText('42,20')
    await expect(card.getByTestId('vorab-recorded')).toContainText('32,20')
    await expect(card).not.toContainText('Schätzung')
    expect(calls).toEqual([{ amount: '42.20', day: '2027-01-08' }])
    await card.screenshot({ path: shotPath(`${width}-3-vorab-recorded.png`) })
  })
}

test('"Ausgefallen" records zero and a refusal is explained', async ({ page }) => {
  const calls: unknown[] = []
  await setup(page, item('expected'), calls, 'real.vorab_recorded')
  await page.goto('/depots/r')
  await page.getByTestId('vorab-none').click()
  await expect(page.getByTestId('vorab-error')).toContainText('schon erfasst')
  expect(calls).toEqual([{ amount: '0', day: '2027-01-08' }])
})

for (const width of [1440, 390]) {
  test(`a year without any modelled fund shows no sum at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const none = { funds: [funds[2]], tax_allowance: null, tax_no_allowance: null, cash_check: 'unknown', missing: null }
    await setup(page, item('expected', none), [])
    await page.goto('/depots/r')
    const card = page.getByTestId('vorab-2026')
    await expect(card.getByTestId('vorab-tax-none')).toHaveText('–')
    await expect(card.getByTestId('vorab-tax-allowance')).toHaveText('–')
    await expect(card.getByTestId('vorab-cash-check')).toContainText('Nicht prüfbar')
    await expect(card.getByTestId('vorab-fund-LT')).toContainText('Nicht modelliert')
    await card.screenshot({ path: shotPath(`${width}-5-vorab-not-modelled.png`) })
    await page.getByTestId('open-items-summary').click()
    const row = page.getByTestId('vorab-expected-row')
    await expect(row).toContainText('nicht vollständig modelliert')
    await expect(row).not.toContainText('€')
    expect(await noOverflow(page)).toBe(true)
  })
}

test('the expected debit is in the open-items list', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const calls: unknown[] = []
  const modelled = { funds: funds.slice(0, 2), complete: true }
  await setup(page, item('expected', modelled), calls)
  await page.goto('/depots/r')
  const summary = page.getByTestId('open-items-summary')
  await expect(summary).toContainText('1 Vorabpauschale offen')
  await summary.click()
  const row = page.getByTestId('vorab-expected-row')
  await expect(row).toContainText('66,47')
  expect(await noOverflow(page)).toBe(true)
  await page.getByTestId('savings-expected').screenshot({ path: shotPath('390-4-vorab-open-items.png') })
  await row.getByTestId('vorab-record').click()
  await expect(page.getByTestId('vorab-amount')).toBeFocused()
  await row.getByTestId('vorab-fail').click()
  await expect(page.getByTestId('vorab-expected-row')).toHaveCount(0)
  expect(calls).toEqual([{ amount: '0', day: '2027-01-08' }])
})
