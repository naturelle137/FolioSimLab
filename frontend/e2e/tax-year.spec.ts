import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Yearly tax report on the depot page (#405). Mocked API with synthetic figures; they are the
// hand-computed ones of backend/tests/test_tax_year.py, which covers the contract.
const row = (key: string, amount: string | null, source = 'estimate') => ({ key, amount, source })
const sections = [
  { key: 'sales', rows: [row('stock_gains', '1299.00'), row('stock_losses', '50.00'), row('stock_net', '1249.00'), row('fund_gains', '547.60'), row('fund_losses', '0'), row('fund_net', '547.60')] },
  { key: 'income', rows: [row('dividends_gross', '300.00', 'broker'), row('dividends_withholding', '85.00', 'broker'), row('dividends_tax', '0'), row('dividends_net', '215.00'), row('other_taxable', '971.57')] },
  { key: 'withheld', rows: [row('kapest', '260.14'), row('soli', '14.31'), row('church_tax', '0')] },
  { key: 'allowance', rows: [row('allowance_total', '1000.00'), row('allowance_used', '1000.00'), row('allowance_unused', '0.00')] },
  { key: 'carry', rows: [row('stock_loss_carry', '0'), row('other_loss_carry', '0')] },
  { key: 'vorab', rows: [row('vorab_amount', '177.10'), row('vorab_taxable', '123.97')] },
]
const report = (over: Record<string, unknown> = {}) => ({
  year: 2026, captured_from: null, opening_history_unknown: true, nothing_taxable: false, modelled: true, sections,
  countries: [
    { country: 'CH', fund: false, withheld: '70.00', creditable: '30.00', reclaimable: '40.00', source: 'broker' },
    { country: 'JP', fund: false, withheld: '12.00', creditable: null, reclaimable: null, source: 'broker' },
  ],
  open_items: 2, notes: ['opening_cost_basis_averaged'], vorab_outlook: '221.76', data_until: null, reminder: true,
  new_year: { year: 2027, amount: '1000.00', maximum: '1000', confirmed: false, stock_loss_carry: '0', other_loss_carry: '0' },
  ...over,
})
const newYear = (amount: string, confirmed: boolean) => ({ year: 2027, amount, maximum: '1000', confirmed, stock_loss_carry: '0', other_loss_carry: '0' })
const takenOver = report({ captured_from: '2026-12-15', nothing_taxable: true, sections: [], countries: [], open_items: 0, notes: [], vorab_outlook: null, reminder: false })

async function setup(page: Page, first: Record<string, unknown>, calls: unknown[] = []) {
  let taxYear = first
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    const depot = () => ({ portfolio_id: 'r', name: 'Mein Depot', kind: 'real', archived: false, vorabpauschale: [], tax_year: taxYear, config: { strategy: { kind: 'passive' }, start_date: '2025-01-02', instruments: [] }, last_day: '2027-01-08', total_value: '26500.00', unpriced_positions: 0, cash: {}, positions: [] })
    if (path === '/api/portfolios/r/tax-year/2027/allowance' && req.method() === 'POST') {
      calls.push(req.postDataJSON())
      const { amount } = req.postDataJSON() as { amount: string }
      taxYear = report({ reminder: false, new_year: newYear(amount, true) })
      return json({ status: 'confirmed' }, 201)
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
  test(`the closed year, its export and the new allowance at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const calls: unknown[] = []
    await setup(page, report(), calls)
    await page.goto('/depots/r')
    const card = page.getByTestId('tax-year')
    await expect(card.getByRole('heading', { level: 2 })).toHaveText('Steuerjahr 2026 abgeschlossen')
    await expect(card.getByTestId('tax-year-headline')).toContainText('260,14')
    await expect(card.getByTestId('tax-year-open')).toContainText('2 erwartete')
    await expect(card.getByTestId('tax-year-html')).toHaveAttribute('href', '/api/portfolios/r/tax-year/2026/export?format=html')
    await expect(card.getByTestId('tax-year-csv')).toHaveAttribute('href', '/api/portfolios/r/tax-year/2026/export?format=csv')
    await expect(card).toContainText('Keine Steuerberatung')
    expect(await noOverflow(page)).toBe(true)
    // The amount field stays inside its box, also on a phone.
    const box = (await card.getByTestId('tax-year-reminder').boundingBox())!
    const field = (await card.getByLabel('Freistellungsauftrag bei diesem Broker (€)').boundingBox())!
    expect(field.x + field.width).toBeLessThanOrEqual(box.x + box.width)
    await card.screenshot({ path: shotPath(`${width}-1-closed.png`) })
    await card.getByText('Alle Angaben').click()
    const all = card.getByTestId('tax-year-all')
    for (const text of ['Aktien: Verluste', 'vom Broker', 'Schätzung', 'CH: beim Quellenstaat erstattbar', 'nicht modelliert', 'Vorabpauschale 2025 (Zufluss Januar 2026)', '221,76', 'zählt erst im Steuerjahr 2027']) {
      await expect(all).toContainText(text)
    }
    expect(await noOverflow(page)).toBe(true)
    await card.screenshot({ path: shotPath(`${width}-2-all-figures.png`) })
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])

    await card.getByLabel('Freistellungsauftrag bei diesem Broker (€)').fill('1001')
    await card.getByTestId('tax-year-confirm').click()
    await expect(card.getByRole('alert')).toContainText('0 bis 1.000,00')
    expect(calls).toEqual([])
    await card.getByLabel('Freistellungsauftrag bei diesem Broker (€)').fill('500,00')
    await card.getByTestId('tax-year-confirm').click()
    await expect(card.getByTestId('tax-year-confirmed')).toContainText('500,00')
    await expect(card.getByTestId('tax-year-reminder')).toHaveCount(0)
    expect(calls).toEqual([{ amount: '500.00' }])

    // A typo can be corrected right away.
    await card.getByTestId('tax-year-change').click()
    await card.getByLabel('Freistellungsauftrag bei diesem Broker (€)').fill('400')
    await card.getByTestId('tax-year-confirm').click()
    await expect(card.getByTestId('tax-year-confirmed')).toContainText('400,00 € (bestätigt)')
    expect(calls).toEqual([{ amount: '500.00' }, { amount: '400' }])
  })

  // Outside January there is no reminder: the sentence reopens the field (#405).
  for (const confirmed of [true, false]) {
    test(`changing a ${confirmed ? 'confirmed' : 'passed-over'} amount outside January at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height })
      const calls: unknown[] = []
      await setup(page, report({ reminder: false, new_year: newYear('40.00', confirmed) }), calls)
      await page.goto('/depots/r')
      const card = page.getByTestId('tax-year')
      const sentence = card.getByTestId('tax-year-confirmed')
      await expect(sentence).toContainText(confirmed ? '40,00 € (bestätigt)' : '40,00 € (nicht bestätigt)')
      const field = card.getByLabel('Freistellungsauftrag bei diesem Broker (€)')
      await expect(field).toHaveCount(0)
      if (confirmed) await card.screenshot({ path: shotPath(`${width}-4-confirmed.png`) })

      // Cancelling keeps the amount and sends nothing.
      await card.getByTestId('tax-year-change').click()
      await field.fill('999')
      await card.getByTestId('tax-year-cancel').click()
      await expect(field).toHaveCount(0)
      await card.getByTestId('tax-year-change').click()
      await expect(field).toHaveValue('40,00')
      expect(calls).toEqual([])
      expect(await noOverflow(page)).toBe(true)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
      if (confirmed) await card.screenshot({ path: shotPath(`${width}-5-changing.png`) })

      await field.fill('400')
      await card.getByTestId('tax-year-confirm').click()
      await expect(sentence).toContainText('400,00 € (bestätigt)')
      await expect(field).toHaveCount(0)
      expect(calls).toEqual([{ amount: '400' }])
    })
  }

  test(`a depot taken over in December at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await setup(page, takenOver)
    await page.goto('/depots/r')
    const card = page.getByTestId('tax-year')
    await expect(card.getByTestId('tax-year-captured')).toContainText('erfasst ab 15.12.2026')
    await expect(card.getByTestId('tax-year-nothing')).toHaveText('Seit der Übernahme ist nichts Steuerpflichtiges passiert.')
    await expect(card.locator('dl')).toHaveCount(0)
    expect(await noOverflow(page)).toBe(true)
    await card.screenshot({ path: shotPath(`${width}-3-taken-over.png`) })
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
  })
}
