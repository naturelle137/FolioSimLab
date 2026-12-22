import { expect, test } from './test'

// Synthetic data in the shape the journal and decision API return (#210).
const event = (sequence: number, type: string, payload: Record<string, unknown>) => ({ sequence, event_time: '2024-02-05T00:00:00Z', type, payload })
const decision = (n: number, kind: string, outcome = 'executed', reason_key: string | null = null) => ({ id: String(n), config_version: 1, day: '2024-02-05', kind, outcome, reason_key, payload: { instrument_id: 'ALT' } })
const late = (n: number, kind: string, outcome: string, reason_key: string | null) => ({ ...decision(n, kind, outcome, reason_key), payload: { instrument_id: 'ALT', booking: 'late', ex_date: '2024-02-01' } })
const journal = [
  event(1, 'SpinOff', { instrument_id: 'ALT', child_instrument_id: '840400', ratio: '0.125', cost_share: '0.125' }),
  event(2, 'StockMerger', { instrument_id: 'FUSA', new_instrument_id: 'NEU', ratio: '2.5', cash_per_share: '0', fraction_price: null, currency: 'EUR' }),
  event(3, 'CashMerger', { instrument_id: 'BAR', cash_per_share: '12', currency: 'EUR' }),
  event(4, 'Delisting', { instrument_id: 'WEG', settlement_price: '1', currency: 'EUR' }),
  event(5, 'Split', { instrument_id: 'ALT', numerator: 4, denominator: 1 }),
  event(6, 'TaxPaid', { amount: { amount: '12.50', currency: 'EUR' }, kind: 'kapest' }),
]
const decisions = [
  decision(1, 'spin_off'), decision(2, 'stock_merger'), decision(3, 'cash_merger'), decision(4, 'delisting'),
  decision(5, 'spin_off', 'rejected', 'spin_off_data_incomplete'),
  // Booked after the ex-date was already simulated (#241).
  late(6, 'split', 'executed', null),
  late(7, 'split', 'rejected', 'late_split_position_changed'),
  late(8, 'spin_off', 'rejected', 'late_action_received_share_changed'),
  { ...late(9, 'stock_merger', 'executed', null), payload: { instrument_id: 'ALT', booking: 'late', ex_date: '2024-02-01', received_share_dividends: '2024-02-02, 2024-02-03' } },
]
const texts = {
  de: {
    journal: 'Transaktionsjournal', decisions: 'Entscheidungen', unknown: 'Keine Angaben',
    events: ['Abspaltung', 'Aktientausch', 'Barabfindung', 'Delisting', 'Aktiensplit', 'Steuerzahlung'],
    kinds: ['Abspaltung', 'Aktientausch', 'Barabfindung', 'Delisting'],
    fields: ['Abgespaltenes Instrument', 'Anteil der Anschaffungskosten', 'Neues Instrument', 'Abrechnungskurs', 'Kapitalertragsteuer', '0,125', '12,5 %', '840400'],
    reason: 'Daten zur Abspaltung unvollständig',
    late: ['Nachträglich gebucht, Ex-Tag 01.02.2024', 'Nachträglich bekannt, Ex-Tag 01.02.2024', 'Split erst nach dem Ex-Tag bekannt', 'Der erhaltene Anteil wurde seither', 'nicht korrigiert (Ex-Tage: 02.02.2024, 03.02.2024)'],
  },
  en: {
    journal: 'Transaction journal', decisions: 'Decisions', unknown: 'No details',
    events: ['Spin-off', 'Stock merger', 'Cash merger', 'Delisting', 'Stock split', 'Tax payment'],
    kinds: ['Spin-off', 'Stock merger', 'Cash merger', 'Delisting'],
    fields: ['Spun-off instrument', 'Share of acquisition cost', 'New instrument', 'Settlement price', 'Capital gains tax', '0.125', '12.5%', '840400'],
    reason: 'Spin-off data incomplete',
    late: ['Booked late, ex-date', 'Known late, ex-date', 'Split known only after its ex-date', 'the received share has since been changed', 'not corrected (ex-dates: '],
  },
} as const

for (const lang of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`corporate actions are labelled (${lang}, ${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await page.route('**/api/**', async (route) => {
        const path = new URL(route.request().url()).pathname
        const responses: Record<string, unknown> = {
          '/api/settings/disclaimer': { accepted: true },
          '/api/settings/language': { language: lang },
          '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetik', config: { strategy: { kind: 'hold' } }, last_day: '2024-02-05', total_value: '1000', unpriced_positions: 0 }],
          '/api/data/status': { instruments: [] },
          '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
          '/api/portfolios/p/journal': journal,
          '/api/portfolios/p/decisions': decisions,
          '/api/portfolios/p/holdings': [],
        }
        await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
      })
      await page.goto('/depots/p')
      const t = texts[lang]
      const section = (name: string) => page.locator('section.card', { has: page.getByRole('heading', { name, exact: true }) })
      await page.getByRole('tab', { name: 'Journal' }).click()
      const rows = section(t.journal).locator('tbody tr')
      await expect(rows).toHaveCount(journal.length)
      for (const [i, name] of t.events.entries()) await expect(rows.nth(i).locator('td').nth(1)).toHaveText(name)
      for (const text of t.fields) await expect(section(t.journal).getByText(text, { exact: true }).first()).toBeVisible()
      await page.getByRole('tab', { name: lang === 'de' ? 'Entscheidungen' : 'Decisions' }).click()
      const headings = section(t.decisions).locator('article h3')
      for (const [i, name] of t.kinds.entries()) await expect(headings.nth(i)).toContainText(name)
      await expect(section(t.decisions)).toContainText(t.reason)
      for (const text of t.late) await expect(section(t.decisions)).toContainText(text)
      for (const name of [t.decisions]) {
        await expect(section(name)).not.toContainText(t.unknown)
        await expect(section(name)).not.toContainText(/[a-z]_[a-z]|SpinOff|StockMerger|CashMerger|kapest/)
      }
      // Every value fits its container without horizontal scrolling.
      await page.getByRole('tab', { name: 'Journal' }).click()
      expect(await section(t.journal).locator('.table-wrap').evaluate((n) => n.scrollWidth - n.clientWidth)).toBeLessThanOrEqual(0)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    })
  }
}
