import { expect, test } from './test'
import type { Page } from '@playwright/test'
import de from '../src/locales/de.json' with { type: 'json' }
import en from '../src/locales/en.json' with { type: 'json' }
import { shotPath } from './screenshot'

// The API is mocked (synthetic data); the backend contract is covered by backend/tests/test_language.py.

type Tree = { [k: string]: string | Tree }
const leaves = (t: Tree, p = ''): [string, string][] =>
  Object.entries(t).flatMap(([k, v]) => (typeof v === 'string' ? [[`${p}${k}`, v] as [string, string]] : leaves(v, `${p}${k}.`)))
const enLeaves = Object.fromEntries(leaves(en as Tree))
/** German catalogue strings that differ from English: none may be visible in the English UI. */
const GERMAN = leaves(de as Tree).filter(([k, v]) => v.length >= 8 && !v.includes('{') && v.trim() === v && v !== enLeaves[k]).map(([, v]) => v)

const portfolio = { portfolio_id: 'p', name: 'Synthetic portfolio', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
const fee = (id: string, name: string, flat: string) => ({
  id, name, flat, percent: '0.0025', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true,
})
const model = {
  model_id: 'syn-ridge', version: 2, kind: 'ridge', status: 'champion', training_start: '2015-01-01', training_end: '2019-12-31',
  benchmark_id: 'syn-world', feature_set_id: 'syn-features-1', metrics: { ic: '0.0312' },
}
const metrics = { twr: '0.2813', xirr: '0.1', cagr: '0.1', volatility: '0.2', max_drawdown: '0.05', sharpe: '1.2', sortino: null, turnover: '0.3', fees: '2.00', taxes: '184.36', dividends: '0' }
const entry = (id: string, name: string, kind: string) => ({
  kind, id, name, strategy_kind: 'passive', status: 'ok', rank: 1, start_value: '9999.00', final_value: '12812.14', metrics,
  decisions: { total: 4, do_nothing: 2, by_type: [{ kind: 'proposal', outcome: 'executed', count: 1 }] },
  crisis: { triggers: 1, by_level: { act: 1 } }, counterfactual: { status: 'ok', fork_date: '2021-04-01', as_of: '2021-05-03', deltas: { final_value: '185.36' } }, variants: [],
})
const report = {
  period: { start: '2021-03-01', end: '2021-05-03' }, conditions: { identical: true, differences: [] },
  agents: [entry('active', 'Active investor', 'portfolio')], benchmarks: [entry('syn-s@1', 'syn-s', 'benchmark')],
}

/** Stateful mock: the language setting is "persisted" for the lifetime of the page. */
async function mockApi(page: Page, initial: 'de' | 'en', puts: string[] = []) {
  let language = initial
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const key = `${req.method()} ${path}`
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (key) {
      case 'GET /api/settings/language': return json({ language })
      case 'PUT /api/settings/language': language = req.postDataJSON().language; puts.push(language); return json({ language })
      case 'GET /api/settings/disclaimer': return json({ accepted: true })
      case 'GET /api/settings/tax-profile': return json({ church_tax_rate: '0.09', joint: false, freistellungsauftrag_share: '1' })
      case 'GET /api/settings/fee-profiles': return json([fee('neobroker', 'Neobroker', '1.00')])
      case 'GET /api/settings/storage': return json({ data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' })
      case 'GET /api/notifications': return json({ enabled: false, chat_id: '', events: ['daily_summary'], token_set: false, last_result: null })
      case 'GET /api/settings/llm': return json({ provider: 'none', endpoint: '', model: '' })
      case 'GET /api/llm/status': return json({ status: 'not_configured', provider: 'none', model: '', reason: null, allowed_models: [] })
      case 'GET /api/data/status': return json({ as_of: '2026-12-11', fx_attribution: 'ECB', fx: [], instruments: [{ instrument_id: 'SYN1', name: 'Synthetic ETF', state: 'stale', first_bar: '2015-01-02', last_bar: '2026-10-01', bar_count: 2900, staleness_days: 71, gaps: [], errors: [] }] })
      case 'GET /api/data/update': return json({ state: 'idle', total: 0, done: 0, current: null, errors: [] })
      case 'GET /api/portfolios': return json([portfolio])
      case 'GET /api/portfolios/p/performance': return json({ metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, valuations: [{ day: '2021-06-04', value: '1600', flags: ['vorabpauschale_not_modelled'] }], series: [{ day: '2021-06-04', value: '1' }] })
      case 'GET /api/compare': return json({ portfolios: [{ portfolio_id: 'p', series: [{ day: '2021-06-04', value: '1' }], metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, split_closed_day_valuations: [] }] })
      case 'GET /api/portfolios/p/holdings': return json([{ instrument_id: 'SYN', quantity: '160', cost: '1500', value: '1600', pnl: '100', weight: '1', price_status: 'ok', lots: [] }])
      case 'GET /api/portfolios/p/journal': return json([{ sequence: 1, event_time: '2021-01-01T00:00:00Z', type: 'Deposit', payload: { amount: '1500', instrument: 'SYN' } }])
      case 'GET /api/portfolios/p/decisions': return json([{ id: '1', day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: 'taxable_sell_avoided', payload: { alternatives: [] } }])
      case 'GET /api/research/models': return json([model])
      case 'GET /api/research/benchmarks': return json([{ id: 'syn-world', version: 1, kind: 'single_instrument', instruments: ['SYN1'], rebalancing: 'cashflow', currency: 'EUR', content_hash: 'cd'.repeat(32), registered_at: '2026-10-01T00:00:00+00:00' }])
      case 'GET /api/research/reports': return json({ reports: [], unreadable: [] })
      case 'GET /api/research/forecasts': return json({ reports: [], unreadable: [] })
      case 'GET /api/knowledge/documents': return json([])
      case 'POST /api/comparison': return json({ report, files: null })
      default: return json({}, 404)
    }
  })
}

const VIEWS = [
  ['overview', '/'], ['portfolios', '/depots'], ['portfolio-detail', '/depots/p'], ['data', '/daten'],
  ['research', '/forschung'], ['knowledge', '/wissen'], ['comparison', '/vergleich'], ['settings', '/einstellungen'],
] as const

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`switch the language in settings and see it persist (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const puts: string[] = []
    await mockApi(page, 'de', puts)
    await page.goto('/einstellungen')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(de.views.settings.title)
    await expect(page.locator('html')).toHaveAttribute('lang', 'de')
    await page.screenshot({ path: shotPath(`settings-de-${width}.png`), fullPage: true })

    await page.getByTestId('language-select').selectOption('en')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(en.views.settings.title)
    await expect(page.getByRole('link', { name: en.nav.comparison })).toBeVisible()
    await expect(page.getByText(en.footer.disclaimer, { exact: true })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('lang', 'en')
    expect(puts).toEqual(['en'])

    await page.reload() // the stored setting wins on the next start
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(en.views.settings.title)
    await expect(page.getByTestId('language-select')).toHaveValue('en')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  })

  test(`every main view renders in English without German leftovers (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const warnings: string[] = []
    page.on('console', (m) => { if (/intlify|vue-i18n|Not found '.*' key/i.test(m.text())) warnings.push(m.text()) })
    await mockApi(page, 'en') // OS locale on first start was English: the backend serves "en"
    for (const [view, path] of VIEWS) {
      await page.goto(path)
      await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible()
      await expect(page.getByRole('navigation', { name: en.nav.label }).getByRole('link', { name: en.nav.settings })).toBeVisible()
      await expect(page.locator('main')).not.toHaveText(/^\s*$/)
      const text = await page.locator('body').innerText()
      expect(GERMAN.filter((s) => text.includes(s)), `German text in ${view}`).toEqual([])
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `overflow in ${view}`).toBe(true)
      await page.screenshot({ path: shotPath(`${view}-en-${width}.png`), fullPage: true })
    }
    expect(warnings).toEqual([])
  })
}

test('numbers, percentages and dates follow the language', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await mockApi(page, 'en')
  await page.goto('/vergleich')
  await page.getByRole('checkbox').first().check()
  await page.getByRole('button', { name: en.comparison.form.run }).click()
  const row = page.getByRole('row', { name: /Active investor Portfolio/ })
  await expect(row).toContainText('28.13%')
  await expect(row).toContainText('12,812.14')
  await page.goto('/einstellungen')
  await page.getByTestId('language-select').selectOption('de')
  await page.goto('/vergleich')
  await page.getByRole('checkbox').first().check()
  await page.getByRole('button', { name: de.comparison.form.run }).click()
  await expect(page.getByRole('row', { name: /Active investor Depot/ })).toContainText('12.812,14')
})
