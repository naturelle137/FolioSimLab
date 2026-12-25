import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Depot page (#403): value, change and gain first, then the open proposals as a compact list.
// Mocked, synthetic data.
const depot = { portfolio_id: 'p', name: 'Echtdepot', kind: 'real', archived: false, config: { strategy: { kind: 'passive' }, start_date: '2026-01-02', instruments: ['SYN1'] }, last_day: '2026-12-22', total_value: '48250.40', unpriced_positions: 0, cash: {}, positions: [] }
const summary = {
  portfolio_id: 'p', name: 'Echtdepot', kind: 'real', day: '2026-12-22', previous_day: '2026-12-21', value: '48250.40',
  change: '-412.30', change_pct: '-0.0085', unrealised: '6120.15', unrealised_pct: '0.1453', stale: [], unpriced: [],
}
const concentration = {
  status: 'open',
  items: [{ status: 'open', response: null, proposal: { id: 'dec-k', payload: {
    key: 'SYN1', name: 'Synthetik AG', as_of: '2026-12-22', weight: '0.35', threshold: '0.20', look_through: null, via: [], not_looked_through: [], redirect: null,
    sale: { name: 'Synthetik AG', quantity: '20', price: '150', price_date: '2026-12-22', gain: '1283.33', fee: '1.00', tax: '74.46', net: '2924.54' },
  } } }],
  unassessed: [{ instrument_id: 'SYN9', name: 'Eigener Fonds ohne Index' }],
}
const marketWatch = {
  status: 'open',
  items: [{ status: 'open', response: null, proposal: { id: 'dec-c', kind: 'crisis_proposal', payload: {
    key: 'SYN1', name: 'Synthetik AG', as_of: '2026-12-22', threshold: '0.20', level: 'review', drawdown: '0.4000',
    peak: '250', peak_day: '2026-01-02', price: '150', price_day: '2026-12-22', history: [],
    sale: { name: 'Synthetik AG', quantity: '46', price: '150', price_date: '2026-12-22', gain: '900.00', fee: '1.00', tax: '12.10', net: '6886.90' },
  } } }],
}

async function mock(page: Page) {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/portfolios/p/summary': summary,
      '/api/portfolios/p/concentration': concentration,
      '/api/portfolios/p/market-watch': marketWatch,
      '/api/portfolios/p/year-end': { status: 'needs_allowance', proposal: null, response: null },
      '/api/portfolios': [depot],
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2026-12-22' },
      '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2026-12-22', value: '48250.40', flags: [] }], series: [] },
      '/api/portfolios/p/holdings': [], '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': [],
      '/api/portfolios/p/savings-plans': { versions: [], current: null },
      '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/compare': { portfolios: [] },
    }
    return route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`value line first, proposals collapsed above the tabs at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mock(page)
    await page.goto('/depots/p')
    const headline = page.getByTestId('depot-headline')
    await expect(headline).toContainText('48.250,40 €')
    await expect(headline).toContainText('-412,30 €')
    await expect(headline).toContainText('+6.120,15 €')
    const list = page.getByTestId('proposals')
    await expect(list.getByTestId('concentration-proposal')).toContainText('geschätzt 74,46 €')
    await expect(list.getByTestId('market-watch-crisis_proposal')).toContainText('Stufe: Prüfen')
    await expect(list.getByTestId('concentration-unassessed')).toContainText('Fondsbestand ohne Durchschau, nicht bewertet')
    await expect(list.getByTestId('year-end-proposal')).toContainText('Pauschbetrag')
    await expect(list.getByRole('button', { name: 'Annehmen' })).toHaveCount(2)
    await expect(list.getByRole('button', { name: 'Details', expanded: false })).toHaveCount(3)
    await expect(list.getByText('Alternative: Nichts tun.').first()).toBeHidden()
    await expect(list.getByText('Handeln')).toHaveCount(0)

    const box = async (locator: ReturnType<Page['locator']>) => (await locator.boundingBox())!
    const head = await box(headline)
    const first = await box(list)
    const tabs = await box(page.getByRole('tablist'))
    expect(head.y + head.height).toBeLessThanOrEqual(first.y)
    expect(first.y + first.height).toBeLessThanOrEqual(tabs.y)
    // Value, today and gain share one line and are visible without scrolling.
    const tops = await headline.locator(':scope > div').evaluateAll((els) => els.map((e) => e.getBoundingClientRect().top))
    expect(new Set(tops).size).toBe(1)
    expect(head.y + head.height).toBeLessThanOrEqual(height)
    // Compact: a collapsed proposal is not a screenful.
    for (const row of await list.locator('.proposal-row').all()) expect((await box(row)).height).toBeLessThan(width > 1000 ? 180 : 360)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    expect((await new AxeBuilder({ page }).include('[data-testid=proposals]').include('[data-testid=depot-headline]').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`collapsed-${width}.png`), fullPage: true })

    const card = list.getByTestId('market-watch-crisis_proposal')
    await card.getByRole('button', { name: 'Details' }).click()
    await expect(card.getByText('Alternative: Nichts tun')).toBeVisible()
    await card.getByRole('button', { name: 'Ablehnen' }).click()
    await expect(card.getByLabel('Begründung')).toBeVisible()
    await page.screenshot({ path: shotPath(`expanded-${width}.png`), fullPage: true })
  })
}
