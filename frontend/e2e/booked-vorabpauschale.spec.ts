import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// The booked Vorabpauschale in the journal (#304). Mocked, synthetic data; what is recorded
// and how a replay uses it is covered by backend/tests/test_booked_vorabpauschale.py.

const entry = {
  sequence: 7, event_time: '2025-01-02T00:00:00+00:00', type: 'Vorabpauschale', causation_id: 'p:vorabpauschale:2024',
  payload: { instrument_id: 'DE000SYNTH10', year: 2024, amount: { amount: '224.40', currency: 'EUR' }, start_price: '140.00000000', end_price: '150.00000000', start_price_day: '2024-07-01' },
}

async function mockApi(page: Page, language: 'de' | 'en') {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/settings/language': { language },
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2025-01-02' },
      '/api/data/update': { state: 'idle', total: 0, done: 0, current: null, errors: [] },
      '/api/instruments': [],
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Fonds', config: { strategy: { kind: 'passive' } }, last_day: '2025-01-02', total_value: '14998.50', unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [], tax_notices: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [] },
      '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [entry],
      '/api/portfolios/p/decisions': [],
    }
    return route.fulfill({ status: path in responses ? 200 : 404, json: responses[path] ?? {} })
  })
}

const texts = {
  de: { type: 'Vorabpauschale', year: 'Kalenderjahr', start: 'Kurs am Jahresanfang', amount: '224,40', date: '1.7.2024' },
  en: { type: 'Vorabpauschale', year: 'Calendar year', start: 'Price at the start of the year', amount: '224.40', date: '2024' },
}

for (const language of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`the booked Vorabpauschale is in the journal at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Journal' }).click()
      const row = page.locator('table.journal tbody tr')
      await expect(row).toContainText(texts[language].type)
      // The year is a year, not the number "2.024".
      await expect(row.locator('dt', { hasText: texts[language].year }).locator('+ dd')).toHaveText('2024')
      await expect(row).toContainText(texts[language].start)
      await expect(row).toContainText(texts[language].amount)
      await expect(row).not.toContainText('start_price')
      const box = await row.boundingBox()
      expect(box!.x).toBeGreaterThanOrEqual(0)
      expect(box!.x + box!.width).toBeLessThanOrEqual(width)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
      await row.scrollIntoViewIfNeeded()
      await page.screenshot({ path: shotPath(`journal-${width}-${language}.png`) })
    })
  }
}
