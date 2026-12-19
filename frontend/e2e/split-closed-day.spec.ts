import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { shotPath } from './screenshot'

// Stored values that are wrong for a split on a closed day (#273). Mocked, synthetic data.
const ccc = { instrument_id: 'CCC', name: 'Synthetik Beispielwerte Aktiengesellschaft' }
const valuation = (day: string, affected: boolean) => ({
  day, value: affected ? '6570' : '3570', flags: affected ? ['performance.split_closed_day_value'] : [],
  ...(affected ? { split_closed_day_instruments: [ccc] } : {}),
})
const texts = {
  de: { days: ['02.03.2021', '03.03.2021'], parts: ['Gespeicherter Depotwert ist falsch', 'Volatilität und maximaler Drawdown', 'Ein neues Depot mit denselben Einstellungen'], other: 'Nicht modelliert oder Datenhinweis' },
  en: { days: ['02/03/2021', '03/03/2021'], parts: ['The stored portfolio value is wrong', 'volatility and the maximum drawdown', 'A new portfolio with the same settings'], other: 'Not modelled or data note' },
} as const

for (const lang of ['de', 'en'] as const) {
  for (const width of [1440, 390, 320]) {
    for (const affected of [true, false]) {
      test(`split on a closed day ${affected ? 'notice' : 'without notice'} (${lang}, ${width}px)`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 })
        await page.route('**/api/**', async (route) => {
          const path = new URL(route.request().url()).pathname
          const responses: Record<string, unknown> = {
            '/api/settings/disclaimer': { accepted: true },
            '/api/settings/language': { language: lang },
            '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetik', config: { strategy: { kind: 'passive' } }, last_day: '2021-03-04', total_value: '3570', unpriced_positions: 0 }],
            '/api/data/status': { instruments: [] },
            '/api/portfolios/p/performance': { metrics: {}, series: [], valuations: [valuation('2021-03-01', false), valuation('2021-03-02', affected), valuation('2021-03-03', affected), valuation('2021-03-04', false)] },
            '/api/portfolios/p/journal': [],
            '/api/portfolios/p/decisions': [],
            '/api/portfolios/p/holdings': [],
          }
          await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
        })
        await page.goto('/depots/p')
        await expect(page.getByTestId('fee-profile')).toBeVisible()
        const notice = page.getByTestId('split-closed-day')
        // The dedicated notice replaces the generic flag line.
        await expect(page.getByText(texts[lang].other)).toHaveCount(0)
        if (!affected) return expect(notice).toHaveCount(0)
        await expect(notice).toHaveCount(1)
        for (const part of texts[lang].parts) await expect(notice).toContainText(part)
        const items = notice.getByRole('listitem')
        await expect(items).toHaveCount(2)
        for (const [i, day] of texts[lang].days.entries()) await expect(items.nth(i)).toContainText(day)
        await expect(items.first()).toContainText(`${ccc.name} (CCC)`)
        const box = (await notice.boundingBox())!
        expect(box.x).toBeGreaterThanOrEqual(0)
        expect(box.x + box.width).toBeLessThanOrEqual(width)
        expect(await notice.evaluate((n) => n.scrollWidth - n.clientWidth)).toBeLessThanOrEqual(0)
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
        expect((await new AxeBuilder({ page }).include('[data-testid="split-closed-day"]').analyze()).violations).toEqual([])
        await page.screenshot({ path: shotPath(`notice-${lang}-${width}.png`) })
      })
    }
  }
}
