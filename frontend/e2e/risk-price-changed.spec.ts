import AxeBuilder from '@axe-core/playwright'
import type { Locator, Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Risk and projection tax of a day whose prices cannot be matched to the stored value (#314).
// Mocked, synthetic data; the figures are covered by backend/tests/test_view_price_basis.py.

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
      '/api/portfolios/p/risk': { status: 'price_changed', as_of: '2025-01-02', unpriced: [] },
      '/api/portfolios/p/projection': { status: 'tax_not_modelled', flags: ['tax_price_changed'], not_modelled: [] },
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
    }
    return route.fulfill({ status: path in responses ? 200 : 404, json: responses[path] ?? {} })
  })
}

const texts = {
  de: { risk: 'nachträglich geändert', tax: 'nachträglich geändert', withdrawal: 'Monatliche Entnahme', box: 'Steuer auf Entnahmen berücksichtigen', run: 'Projektion berechnen' },
  en: { risk: 'changed afterwards', tax: 'changed afterwards', withdrawal: 'Monthly withdrawal', box: 'Include tax on withdrawals', run: 'Calculate projection' },
}

async function expectInside(card: Locator, notice: Locator, width: number) {
  const box = (await notice.boundingBox())!
  const outer = (await card.boundingBox())!
  expect(box.x).toBeGreaterThanOrEqual(outer.x)
  expect(box.x + box.width).toBeLessThanOrEqual(Math.min(width, outer.x + outer.width))
}

for (const language of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`risk and projection name a price changed later at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/depots/p')
    await page.getByRole('tab', { name: /^(Analyse|Analysis)$/ }).click()

      const risk = page.getByTestId('risk')
      const notice = risk.getByTestId('risk-price-changed')
      await expect(notice).toContainText(texts[language].risk)
      await expect(risk.locator('table, dl')).toHaveCount(0)
      await expectInside(risk, notice, width)

      const projection = page.getByTestId('projection')
      await projection.getByLabel(texts[language].withdrawal).fill('100')
      await projection.getByLabel(texts[language].box).check()
      await projection.getByRole('button', { name: texts[language].run }).click()
      const reason = projection.getByTestId('projection-tax-not-modelled')
      await expect(reason).toContainText(texts[language].tax)
      await expectInside(projection, reason, width)

      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
      await risk.screenshot({ path: shotPath(`risk-${width}-${language}.png`) })
      await projection.screenshot({ path: shotPath(`projection-${width}-${language}.png`) })
    })
  }
}
