import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// "Depotauszug abgleichen" on a real depot (#380): import -> diff -> book. Mocked API with
// synthetic data; the backend contract (parsers, diff, booking, replay) is covered by
// backend/tests/test_reconcile.py and test_depot_export.py.
const instrument = { instrument_id: 'SYN1', name: 'Synthetik ETF', isin: 'DE000SYNTH01', currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2024-01-02', last_bar: '2024-06-28', staleness_days: 0 }
const position = (over: Record<string, unknown>) => ({ instrument_id: 'SYN1', name: 'Synthetik ETF', isin: 'DE000SYNTH01', bookable: true, app_quantity: '10', broker_quantity: '10', app_cost: '200.00', broker_cost: '200.00', app_avg_cost: '20.0000', broker_avg_cost: '20.0000', quantity_delta: '0', cost_delta: '0.00', ...over })
const quantityCost = position({ status: 'quantity_cost', broker_quantity: '12.5', broker_cost: '240.00', broker_avg_cost: '19.2000', quantity_delta: '2.5', cost_delta: '40.00' })
const missing = position({ status: 'missing_in_app', instrument_id: 'SYN2', name: 'Synthetik Aktie', isin: 'DE000SYNTH02', app_quantity: '0', broker_quantity: '1000', app_cost: '0.00', broker_cost: '10500.00', quantity_delta: '1000', cost_delta: '10500.00' })
const ing = 'ISIN;Name;Stück/Nominal;Einstandskurs;Währung\r\nDE000SYNTH01;Synthetik ETF;12,5;19,20;EUR\r\n'

async function setup(page: Page, calls: { path: string; body: Record<string, unknown> }[]) {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    const depot = { portfolio_id: 'r', name: 'Mein Depot', kind: 'real', archived: false, config: { strategy: { kind: 'passive' }, start_date: '2024-01-02', instruments: ['SYN1'] }, last_day: '2024-06-28', total_value: '1000.00', unpriced_positions: 0, cash: {}, positions: [] }
    if (req.method() === 'POST' && path.startsWith('/api/portfolios/r/reconcile')) {
      const body = req.postDataJSON()
      calls.push({ path, body })
      if ((body.csv as string).includes('kaputt')) return json({ detail: 'reconcile.import_invalid:3:quantity_format' }, 422)
      if (path.endsWith('/book')) return json({ format: 'ing-depotuebersicht', format_version: 1, as_of: '2024-06-28', matching: 2, differences: [], matches: [position({ status: 'match', broker_quantity: '12.5', app_quantity: '12.5', app_cost: '240.00', broker_cost: '240.00' }), position({ status: 'match', isin: 'DE000SYNTH02', name: 'Synthetik Aktie' })], booked: [7, 8] }, 201)
      return json({ format: 'ing-depotuebersicht', format_version: 1, as_of: '2024-06-28', matching: 1, differences: [quantityCost, missing], matches: [position({ status: 'match', isin: 'DE000SYNTH09', name: 'Synthetik Anleihe' })], booked: [] })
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
      '/api/portfolios/r/holdings': [], '/api/portfolios/r/journal': [], '/api/portfolios/r/decisions': [],
      '/api/portfolios/r/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/r/savings-plans': { versions: [], current: null },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)
const open = async (page: Page) => {
  await page.goto('/depots/r')
  await page.getByRole('tab', { name: 'Journal' }).click()
  await page.getByTestId('reconcile-open').click()
}
const upload = (page: Page, text: string, encoding: BufferEncoding = 'utf-8') =>
  page.getByTestId('reconcile-file').setInputFiles({ name: 'depot.csv', mimeType: 'text/csv', buffer: Buffer.from(text, encoding) })

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`import, diff and book at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const calls: { path: string; body: Record<string, unknown> }[] = []
    await setup(page, calls)
    await open(page)
    await upload(page, ing, 'latin1') // Windows-1252 file: the umlauts survive
    await page.getByTestId('reconcile-compare').click()
    const diffs = page.getByTestId('reconcile-diff')
    await expect(diffs).toHaveCount(2)
    await expect(page.getByTestId('reconcile-summary')).toContainText('ING Depotübersicht')
    await expect(page.getByTestId('reconcile-summary')).toContainText('2 Abweichungen, 1 stimmen überein')
    await expect(diffs.nth(0)).toContainText('hier 10 Stück für 200,00 €, beim Broker 12,5 Stück für 240,00 €')
    await expect(diffs.nth(1)).toContainText('im Depot nicht vorhanden')
    await expect(page.getByTestId('reconcile-matches')).not.toHaveAttribute('open', '') // matches are collapsed
    expect(calls[0]!.body.csv).toContain('Stück/Nominal')
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-1-diff.png`), fullPage: true })
    const results = await new AxeBuilder({ page }).analyze()
    expect(results.violations).toEqual([])
    await page.getByTestId('reconcile-pick-DE000SYNTH02').uncheck()
    await expect(page.getByTestId('reconcile-book')).toHaveText('Eine Korrektur buchen')
    await page.getByTestId('reconcile-pick-DE000SYNTH02').check()
    await page.getByTestId('reconcile-book').click()
    await expect(page.getByTestId('reconcile-done')).toContainText('Keine Abweichungen mehr')
    await expect(diffs).toHaveCount(0)
    expect(calls[1]).toMatchObject({ path: '/api/portfolios/r/reconcile/book', body: { isins: ['DE000SYNTH01', 'DE000SYNTH02'] } })
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-2-booked.png`), fullPage: true })
  })
}

test('an unreadable file is refused with line and reason, nothing is booked', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const calls: { path: string; body: Record<string, unknown> }[] = []
  await setup(page, calls)
  await open(page)
  await upload(page, 'isin,quantity,avg_cost\nDE000SYNTH01,10,20\nDE000SYNTH02,kaputt,1\n')
  await page.getByTestId('reconcile-compare').click()
  await expect(page.getByTestId('reconcile-error')).toContainText('Zeile 3: Stückzahl nicht lesbar. Es wurde nichts gebucht.')
  await expect(page.getByTestId('reconcile-book')).toHaveCount(0)
  expect(calls.map((c) => c.path)).toEqual(['/api/portfolios/r/reconcile'])
  await page.screenshot({ path: shotPath('1440-3-refused.png'), fullPage: true })
})
