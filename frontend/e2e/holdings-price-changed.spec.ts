import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Holdings whose prices cannot be matched to the stored value (#310). Mocked, synthetic data;
// which prices are used is covered by backend/tests/test_holdings_price_basis.py.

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
      '/api/portfolios/p/holdings': [{ instrument_id: 'DE000SYNTH10', quantity: '99.99', cost: '10000.00', value: null, pnl: null, weight: null, price_status: 'changed', tradable: true, lots: [] }],
      '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [] },
      '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
    }
    return route.fulfill({ status: path in responses ? 200 : 404, json: responses[path] ?? {} })
  })
}

const texts = {
  de: { notice: 'nachträglich geändert', cell: '(Kurs nachträglich geändert)' },
  en: { notice: 'changed afterwards', cell: '(Price changed later)' },
}

for (const language of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`holdings name a price changed later at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/depots/p')
      await page.getByRole('tab', { name: language === 'de' ? 'Positionen' : 'Positions' }).click()
      const notice = page.getByTestId('holdings-price-changed')
      await expect(notice).toContainText(texts[language].notice)
      const card = page.locator('section.card', { has: notice })
      await expect(card.locator('tbody tr')).toContainText(texts[language].cell)
      const box = (await notice.boundingBox())!
      const table = (await card.locator('.table-wrap').boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
      expect(box.y + box.height).toBeLessThanOrEqual(table.y)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
      await card.screenshot({ path: shotPath(`holdings-${width}-${language}.png`) })
    })
  }
}
