import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import { shotPath } from './screenshot'

const months = 240
const curve = (start: number, rate: number) => Array.from({ length: months + 1 }, (_, i) => (start * (1 + rate) ** i + 200 * i).toFixed(2))
const projection = {
  status: 'ok', months, paths: 1000, seed: 42, probability: '0.6125', target: '100000.00', block_days: 21, returns: 700,
  percentiles: { '5': curve(10000, 0.0015), '25': curve(10000, 0.004), '50': curve(10000, 0.006), '75': curve(10000, 0.008), '95': curve(10000, 0.011) },
  return_source: 'benchmark', benchmark: 'SYN-BM', benchmark_price_return_only: true, not_modelled: ['taxes', 'fees', 'inflation'], as_of: '2021-06-04',
}

async function mock(page: import('@playwright/test').Page, response: { status: number; body: unknown }, sent: unknown[] = []) {
  const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '10000.00', unpriced_positions: 0 }
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/portfolios/p/projection') {
      sent.push(request.postDataJSON())
      return route.fulfill({ json: response.body, status: response.status })
    }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true }, '/api/portfolios': [portfolio], '/api/data/status': { instruments: [] },
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] }, '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': [], '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

for (const width of [1440, 390]) {
  test(`projection panel at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const sent: unknown[] = []
    await mock(page, { status: 200, body: projection }, sent)
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: /^(Analyse|Analysis)$/ }).click()
    const panel = page.getByTestId('projection')
    await expect(panel.getByRole('heading', { name: 'Zielprojektion (Monte-Carlo)' })).toBeVisible()
    await expect(panel).toContainText('Projektion, keine Prognose')
    await panel.getByLabel('Zielwert (€)').fill('100000')
    await panel.getByLabel('Horizont (Jahre)').fill('20')
    await panel.getByLabel('Monatliche Sparrate (€)').fill('200')
    await panel.getByRole('button', { name: 'Projektion berechnen' }).click()
    await expect(page.getByTestId('projection-probability')).toContainText('61,3')
    expect(sent).toEqual([{ target: '100000', years: 20, monthly_contribution: '200', benchmark: null }])
    await expect(panel).toContainText('Vergleichsinstruments SYN-BM (Depothistorie zu kurz oder nicht täglich)')
    await expect(panel).toContainText('Steuern, Gebühren und Inflation sind nicht modelliert')
    const canvas = panel.locator('.chart canvas').first()
    await expect(canvas).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    // Form fields and chart stay inside the panel and the viewport, without overlapping each other.
    const box = async (sel: string) => panel.locator(sel).first().boundingBox()
    const form = await box('form'), chart = await box('.chart')
    expect(form && chart && form.y + form.height <= chart.y + 1).toBe(true)
    for (const b of [form, chart]) { expect(b!.x).toBeGreaterThanOrEqual(0); expect(b!.x + b!.width).toBeLessThanOrEqual(width) }
    const inputs = await panel.locator('input').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (const [i, a] of inputs.entries()) for (const b of inputs.slice(i + 1)) expect(a.right <= b.left + 1 || a.bottom <= b.top + 1 || b.right <= a.left + 1 || b.bottom <= a.top + 1).toBe(true)
    await panel.screenshot({ path: shotPath(`projection-${width}.png`) })
  })
}

test('projection shows insufficient history and errors without numbers', async ({ page }) => {
  await mock(page, { status: 200, body: { status: 'insufficient_history', returns: 10, required: 252 } })
  await page.goto('/depots/p')
    await page.getByRole('tab', { name: /^(Analyse|Analysis)$/ }).click()
  const panel = page.getByTestId('projection')
  await panel.getByRole('button', { name: 'Projektion berechnen' }).click()
  await expect(panel).toContainText('10 Tagesrenditen, benötigt 252')
  await expect(panel.locator('canvas')).toHaveCount(0)
})

test('projection failure is announced', async ({ page }) => {
  await mock(page, { status: 422, body: { detail: 'x' } })
  await page.goto('/depots/p')
    await page.getByRole('tab', { name: /^(Analyse|Analysis)$/ }).click()
  await page.getByRole('button', { name: 'Projektion berechnen' }).click()
  await expect(page.getByRole('alert')).toContainText('konnte nicht berechnet werden')
})

const withdrawalResult = { ...projection, success_probability: '0.8', depletion_month: { '5': 150, '25': 190, '50': null }, monthly_withdrawal: '1500.00', withdrawal_start_month: 60, indexation: '2' }

for (const [width, scheme] of [[1440, 'light'], [1440, 'dark'], [390, 'light']] as const) {
  test(`projection withdrawals: Reichweite and success at ${width}px (${scheme})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.emulateMedia({ colorScheme: scheme })
    const sent: unknown[] = []
    await mock(page, { status: 200, body: withdrawalResult }, sent)
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: /^(Analyse|Analysis)$/ }).click()
    const panel = page.getByTestId('projection')
    await panel.getByLabel('Monatliche Entnahme (€)').fill('1500')
    await panel.getByLabel('Entnahmebeginn (Monat)').fill('60')
    await panel.getByLabel('Anpassung der Entnahme (% p. a.)').fill('2')
    await panel.getByRole('button', { name: 'Projektion berechnen' }).click()
    await expect(page.getByTestId('projection-success')).toContainText('80')
    await expect(page.getByTestId('projection-reach')).toContainText('nicht erschöpft im Horizont')
    await expect(page.getByTestId('projection-reach')).toContainText('15 Jahre 10 Monate')
    expect(sent).toEqual([{ target: '100000', years: 20, monthly_contribution: '200', benchmark: null, monthly_withdrawal: '1500', withdrawal_start_month: 60, indexation: '2' }])
    await expect(panel.locator('.chart canvas').first()).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const inputs = await panel.locator('input').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (const [i, a] of inputs.entries()) for (const b of inputs.slice(i + 1)) expect(a.right <= b.left + 1 || a.bottom <= b.top + 1 || b.right <= a.left + 1 || b.bottom <= a.top + 1).toBe(true)
    const axe = await new AxeBuilder({ page }).include('[data-testid="projection"]').analyze()
    expect(axe.violations).toEqual([])
    await panel.screenshot({ path: shotPath(`projection-withdrawal-${width}-${scheme}.png`) })
  })
}

const taxResult = { ...withdrawalResult, tax_model: 'gain_share', tax_paid_median: '4321.00', tax_flags: ['vorabpauschale_not_modelled', 'loss_pots_simplified', 'rules_extrapolated'], not_modelled: ['fees', 'inflation'] }

for (const width of [1440, 390]) {
  test(`projection tax on withdrawals lists assumptions at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const sent: unknown[] = []
    await mock(page, { status: 200, body: taxResult }, sent)
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: /^(Analyse|Analysis)$/ }).click()
    const panel = page.getByTestId('projection')
    await panel.getByLabel('Monatliche Entnahme (€)').fill('1500')
    await panel.getByLabel('Steuer auf Entnahmen berücksichtigen').check()
    await panel.getByRole('button', { name: 'Projektion berechnen' }).click()
    const tax = page.getByTestId('projection-tax')
    await expect(tax).toContainText('Vorabpauschale wird nicht berücksichtigt')
    await expect(tax).toContainText('Verlusttöpfe sind vereinfacht')
    await expect(tax).toContainText('letzten Regeltabelle')
    await expect(tax).toContainText('4.321')
    await expect(panel).toContainText('Gebühren und Inflation sind nicht modelliert')
    await expect(panel).not.toContainText('Steuern, Gebühren')
    expect(sent).toEqual([{ target: '100000', years: 20, monthly_contribution: '200', benchmark: null, monthly_withdrawal: '1500', withdrawal_start_month: 0, indexation: '0', tax_model: 'gain_share' }])
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const inputs = await panel.locator('input').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (const [i, a] of inputs.entries()) for (const b of inputs.slice(i + 1)) expect(a.right <= b.left + 1 || a.bottom <= b.top + 1 || b.right <= a.left + 1 || b.bottom <= a.top + 1).toBe(true)
    const axe = await new AxeBuilder({ page }).include('[data-testid="projection"]').analyze()
    expect(axe.violations).toEqual([])
    await panel.screenshot({ path: shotPath(`projection-tax-${width}.png`) })
  })
}

// Prices that are not daily (#321): the panel names the reason and the benchmark field as the way out.
const notDaily = {
  portfolio: {
    body: { status: 'prices_not_daily', steps_per_year: '12.17', return_source: 'portfolio', benchmark: null },
    de: ['nicht täglich vor (etwa 12 Kursschritte pro Jahr)', '„Vergleichsinstrument“'],
    en: ['not daily (about 12 price steps a year)', '“Benchmark instrument”'],
  },
  benchmark: {
    body: { status: 'prices_not_daily', steps_per_year: '52.14', return_source: 'benchmark', benchmark: 'SYN-BM' },
    de: ['Auch das Vergleichsinstrument SYN-BM hat keine täglichen Kurse (etwa 52 ', 'ein anderes Vergleichsinstrument'],
    en: ['The benchmark SYN-BM has no daily prices either (about 52 ', 'another benchmark'],
  },
}

for (const language of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    for (const [source, c] of Object.entries(notDaily)) {
      test(`projection says why prices that are not daily (${source}) do not run at ${width}px (${language})`, async ({ page }) => {
        await page.setViewportSize({ width, height: 900 })
        await mock(page, { status: 200, body: c.body })
        await page.route('**/api/settings/language', route => route.fulfill({ json: { language } }))
        await page.goto('/depots/p')
    await page.getByRole('tab', { name: /^(Analyse|Analysis)$/ }).click()
        const panel = page.getByTestId('projection')
        await panel.locator('button').click()
        const notice = page.getByTestId('projection-prices-not-daily')
        for (const text of c[language]) await expect(notice).toContainText(text)
        await expect(panel.locator('canvas')).toHaveCount(0)
        await expect(page.getByTestId('projection-probability')).toHaveCount(0)
        await expect(panel.getByLabel(language === 'de' ? 'Vergleichsinstrument (optional' : 'Benchmark instrument (optional')).toBeEditable()
        const box = (await notice.boundingBox())!, outer = (await panel.boundingBox())!
        expect(box.x).toBeGreaterThanOrEqual(outer.x)
        expect(box.x + box.width).toBeLessThanOrEqual(Math.min(width, outer.x + outer.width))
        expect((await panel.locator('form').boundingBox())!.y + (await panel.locator('form').boundingBox())!.height).toBeLessThanOrEqual(box.y + 1)
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
        expect((await new AxeBuilder({ page }).include('[data-testid="projection"]').analyze()).violations).toEqual([])
        await panel.screenshot({ path: shotPath(`projection-not-daily-${source}-${width}-${language}.png`) })
      })
    }
  }
}
