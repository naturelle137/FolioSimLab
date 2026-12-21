import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Comparison report and overview name stored values that are wrong for a split (#275). Mocked, synthetic data.
const ccc = { instrument_id: 'CCC', name: 'Synthetik Beispielwerte Aktiengesellschaft' }
const name = 'Synthetisches Langzeitdepot mit Krisenregel'
const texts = {
  de: { day: '02.03.2021', title: 'Gespeicherter Depotwert ist falsch', report: 'Die Kennzahlen dieser Depots sind verzerrt', overview: 'Vergleichskurve dieser Depots', run: 'Bericht erstellen' },
  en: { day: '02/03/2021', title: 'The stored portfolio value is wrong', report: 'The figures of these portfolios are distorted', overview: 'comparison curve of these portfolios', run: 'Create report' },
} as const

const entry = (affected: boolean) => ({
  kind: 'portfolio', id: 'p', name, strategy_kind: 'target_weights', status: 'ok', rank: 1, final_value: '3570.00',
  metrics: { twr: '0', xirr: '0', max_drawdown: '-0.4566', fees: '0', taxes: '0' },
  decisions: { total: 0, do_nothing: 0, by_type: [] }, crisis: { triggers: 0, by_level: {} }, variants: [],
  ...(affected ? { split_closed_day: [{ day: '2021-03-02', instruments: [ccc] }] } : {}),
})

async function mockApi(page: Page, lang: string, affected: boolean) {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    const valuation = (day: string, wrong: boolean) => ({
      day, value: wrong ? '6570' : '3570', flags: wrong ? ['performance.split_closed_day_value'] : [],
      ...(wrong ? { split_closed_day_instruments: [ccc] } : {}),
    })
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/language': { language: lang },
      '/api/portfolios': [{ portfolio_id: 'p', name, config: { strategy: { kind: 'passive' } }, last_day: '2021-03-03', total_value: '3570', unpriced_positions: 0 }],
      '/api/data/status': { instruments: [] },
      '/api/portfolios/p/performance': { metrics: {}, series: [], valuations: [valuation('2021-03-01', false), valuation('2021-03-02', affected)] },
      '/api/portfolios/p/decisions': [],
      '/api/compare': { portfolios: [{ portfolio_id: 'p', series: [], metrics: {}, split_closed_day_valuations: affected ? [valuation('2021-03-02', true)] : [] }] },
      '/api/research/benchmarks': [],
      '/api/comparison': {
        report: { period: { start: '2021-03-01', end: '2021-03-03' }, conditions: { identical: true, differences: [] }, agents: [entry(affected)], benchmarks: [] },
        files: null,
      },
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

async function checkNotice(page: Page, width: number, parts: readonly string[], shot: string) {
  const notice = page.getByTestId('split-closed-day')
  await expect(notice).toHaveCount(1)
  for (const part of parts) await expect(notice).toContainText(part)
  await expect(notice.getByRole('listitem')).toHaveCount(1)
  await expect(notice.getByRole('listitem')).toContainText(`${ccc.name} (CCC)`)
  const box = (await notice.boundingBox())!
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(width)
  expect(await notice.evaluate((n) => n.scrollWidth - n.clientWidth)).toBeLessThanOrEqual(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  expect((await new AxeBuilder({ page }).include('[data-testid="split-closed-day"]').analyze()).violations).toEqual([])
  await notice.scrollIntoViewIfNeeded()
  await page.screenshot({ path: shotPath(shot) })
}

for (const lang of ['de', 'en'] as const) {
  for (const width of [1440, 390, 320]) {
    for (const affected of [true, false]) {
      const what = affected ? 'notice' : 'without notice'
      test(`comparison report split ${what} (${lang}, ${width}px)`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 })
        await mockApi(page, lang, affected)
        await page.goto('/vergleich')
        await page.getByLabel(name).check()
        await page.getByRole('button', { name: texts[lang].run }).click()
        await expect(page.getByRole('cell', { name }).first()).toBeVisible()
        if (!affected) return expect(page.getByTestId('split-closed-day')).toHaveCount(0)
        await checkNotice(page, width, [texts[lang].title, texts[lang].report, texts[lang].day], `comparison-${lang}-${width}.png`)
      })

      test(`overview split ${what} (${lang}, ${width}px)`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 })
        await mockApi(page, lang, affected)
        await page.goto('/')
        await expect(page.getByRole('heading', { name, level: 3 })).toBeVisible()
        if (!affected) return expect(page.getByTestId('split-closed-day')).toHaveCount(0)
        await checkNotice(page, width, [texts[lang].title, texts[lang].overview, texts[lang].day], `overview-${lang}-${width}.png`)
      })
    }
  }
}
