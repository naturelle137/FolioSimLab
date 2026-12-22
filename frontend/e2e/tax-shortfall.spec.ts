import { expect, test } from './test'
import { shotPath } from './screenshot'

// Synthetic data in the shape the decision API returns (#249).
const decision = {
  id: 'p:2024-01-02:1', config_version: 1, day: '2024-01-02', kind: 'tax_shortfall', outcome: 'executed', reason_key: 'vorabpauschale_shortfall',
  payload: { as_of: '2024-01-02', year: '2023', tax: '1580.65', cash_before: '1000.00', amount: '580.65', rationale: { key: 'tax.rationale.vorabpauschale_shortfall', params: {} } },
}
const texts = {
  de: { kind: 'Nachschuss für die Steuer', reason: 'der fehlende Betrag wurde eingezahlt', parts: ['1.580,65', '1.000,00', '580,65', '§ 44'] },
  en: { kind: 'Payment to cover tax', reason: 'the missing amount was paid in', parts: ['1,580.65', '1,000.00', '580.65', '§ 44'] },
} as const

for (const lang of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`a tax shortfall is shown (${lang}, ${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await page.route('**/api/**', async (route) => {
        const path = new URL(route.request().url()).pathname
        const responses: Record<string, unknown> = {
          '/api/settings/disclaimer': { accepted: true },
          '/api/settings/language': { language: lang },
          '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetik', config: { strategy: { kind: 'target_weights' } }, last_day: '2024-01-02', total_value: '1000', unpriced_positions: 0 }],
          '/api/data/status': { instruments: [] },
          '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
          '/api/portfolios/p/journal': [],
          '/api/portfolios/p/decisions': [decision],
          '/api/portfolios/p/holdings': [],
        }
        await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
      })
      await page.goto('/depots/p')
      const notice = page.getByTestId('tax-shortfall')
      for (const part of texts[lang].parts) await expect(notice).toContainText(part)
      await page.getByRole('tab', { name: lang === 'de' ? 'Entscheidungen' : 'Decisions' }).click()
      const entry = page.locator('article').filter({ has: page.getByRole('heading', { name: texts[lang].kind }) })
      await expect(entry).toContainText(texts[lang].reason)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await page.screenshot({ path: shotPath(`${lang}-${width}.png`) })
    })
  }
}
