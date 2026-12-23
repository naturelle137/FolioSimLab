import { expect, test } from './test'
import type { Locator, Page } from '@playwright/test'
import de from '../src/locales/de.json' with { type: 'json' }
import en from '../src/locales/en.json' with { type: 'json' }
import { withdrawalReport } from './fixtures/withdrawal-report'
import { shotPath } from './screenshot'

const MESSAGES = { de, en }

// Screenshots for the user guides and READMEs, German (docs/screenshots) and English
// (docs/screenshots/en). The API is mocked with synthetic data; no real market data. To update the
// guide images (the 390 px set is only evidence, so it is filtered out):
//   E2E_SCREENSHOT_DIR=../docs/screenshots pnpm e2e docs-screenshots -g 1440px
// (PowerShell: set $env:E2E_SCREENSHOT_DIR first.)

const portfolio = { portfolio_id: 'p', name: '', config: { strategy: { kind: 'passive' }, fee_profile: { name: 'Neobroker', flat: '0', percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
type Lang = 'de' | 'en'
const NAMES = {
  de: { portfolio: 'Synthetisches Depot', etf: 'Synthetik Welt-ETF', stock: 'Synthetik Aktie AG', own: 'Eigene Synthetik-Aktie', bank: 'Direktbank' },
  en: { portfolio: 'Synthetic portfolio', etf: 'Synthetic World ETF', stock: 'Synthetic Stock AG', own: 'Own synthetic share', bank: 'Direct bank' },
}
const manual = { instrument_id: 'DE000A000002', name: '', state: 'ok', first_bar: '2024-01-02', last_bar: '2026-12-10', bar_count: 36, staleness_days: 1, gaps: [], errors: [], user_added: true, manual: true }
const instrument = { instrument_id: 'SYN1', name: '', state: 'ok', first_bar: '2015-01-02', last_bar: '2026-12-10', bar_count: 2900, staleness_days: 1, gaps: [], errors: [] }
const stale = {
  instrument_id: 'SYN2', name: '', state: 'stale', first_bar: '2018-03-01', last_bar: '2026-10-01',
  bar_count: 2100, staleness_days: 71, gaps: [{ after: '2020-02-01', before: '2020-02-10', days: 9 }],
  errors: [{ provider: 'yahoo', occurred_at: '2026-12-10T08:00:00Z', message_key: 'data.error.network', detail: 'timeout' }],
}
const fee = (id: string, name: string, flat: string) => ({
  id, name, flat, percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true,
})
// The single synthetic position, as the risk section computes it.
const risk = {
  status: 'ok', as_of: '2021-06-04', unpriced: [], top_n: { '1': '1.000000' }, herfindahl: '1.000000',
  currency: { EUR: '1.000000' }, asset_type: { equity: '1.000000' }, sector: { unknown: '1.000000' }, not_looked_through: [],
}

async function mockApi(page: Page, lang: Lang) {
  const n = NAMES[lang]
  const responses: Record<string, unknown> = {
    'GET /api/settings/language': { language: lang },
    'GET /api/settings/disclaimer': { accepted: true },
    'GET /api/settings/tax-profile': { church_tax_rate: '0.09', joint: true, freistellungsauftrag_share: '1' },
    'GET /api/settings/fee-profiles': [fee('neobroker', 'Neobroker', '1.00'), fee('direktbank', n.bank, '4.90')],
    'GET /api/settings/storage': { data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' },
    'GET /api/settings/update-check': { enabled: false },
    'GET /api/settings/onboarding': { status: 'done', step: 'portfolio' },
    'GET /api/settings/llm': { provider: 'none', endpoint: '', model: '' },
    'GET /api/llm/status': { status: 'not_configured', provider: 'none', model: '', reason: null, allowed_models: [] },
    'GET /api/update': { notice: null },
    'GET /api/notifications': { enabled: false, chat_id: '', events: ['daily_summary'], token_set: false, last_result: null },
    'GET /api/data/status': { as_of: '2026-12-11', fx_attribution: 'ECB', fx: [], instruments: [{ ...instrument, name: n.etf }, { ...stale, name: n.stock }, { ...manual, name: n.own }] },
    'GET /api/instruments': [{ instrument_id: manual.instrument_id, name: n.own, ticker: null, home_ticker: null, data_from: null, manual_prices: true }],
    [`GET /api/instruments/${manual.instrument_id}/prices`]: [{ day: '2026-12-10', price: '24.50' }],
    'GET /api/data/update': { state: 'done', total: 2, done: 2, current: null, errors: [] },
    'GET /api/portfolios': [{ ...portfolio, name: n.portfolio }],
    'GET /api/portfolios/p/performance': { metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, valuations: [{ day: '2021-06-04', value: '1600', flags: ['opening_cost_basis_averaged', 'vorabpauschale_not_modelled'] }], series: [{ day: '2021-06-04', value: '1' }] },
    'GET /api/compare': { portfolios: [{ portfolio_id: 'p', series: [{ day: '2021-06-04', value: '1' }], metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, split_closed_day_valuations: [] }] },
    'GET /api/portfolios/p/holdings': [{ instrument_id: 'SYN', quantity: '160', cost: '1500', value: '1600', pnl: '100', weight: '1', price_status: 'ok', lots: [{ id: 1, acquired_at: '2021-01-01T00:00:00Z', quantity: '160', cost: '1500', currency: 'EUR' }] }],
    'GET /api/portfolios/p/journal': [{ sequence: 2, event_time: '2021-01-02T00:00:00Z', type: 'Buy', payload: { instrument: 'SYN' } }],
    'GET /api/portfolios/p/decisions': [{ id: '1', config_version: 1, day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: 'taxable_sell_avoided', payload: { alternatives: [{ action: 'sell', instrument_id: 'SYN', excess: '12.5', reason_key: 'taxable_sell_avoided' }] } }],
    'GET /api/portfolios/p/withdrawals': withdrawalReport,
    'GET /api/portfolios/p/risk': risk,
    'GET /api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [{ version: 1, effective_from: '2021-01-01', reason: 'initial', plans: [
      { id: '1', instrument_id: 'SYN', amount: '100', day: 1, start: '2021-01', end: null, pause_start: null, pause_end: null },
      { id: '2', instrument_id: 'SYN2', amount: '50', day: 15, start: '2021-02', end: null, pause_start: '2021-06', pause_end: '2021-08' },
    ] }] },
  }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    await route.fulfill({ json: responses[key] ?? {}, status: key in responses ? 200 : 404 })
  })
}

async function shoot(page: Page, lang: Lang, name: string, width: number, element?: Locator) {
  await expect(page.getByRole('navigation', { name: MESSAGES[lang].nav.label })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `overflow in ${name}`).toBe(true)
  const prefix = lang === 'en' ? 'en/' : ''
  const file = width === 1440 ? `${prefix}${name}.png` : `narrow/${lang}-${name}-${width}.png`
  const options = { path: shotPath(file, ''), animations: 'disabled' as const }
  if (element) await element.screenshot(options)
  else await page.screenshot({ ...options, fullPage: true })
}

// The native date field follows the browser's own language, not only the context locale,
// so each language gets its own browser.
const BROWSER = { de: { locale: 'de-DE', env: 'de_DE' }, en: { locale: 'en-GB', env: 'en_GB' } }

for (const lang of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`${lang} documentation screenshots at ${width}px`, async ({ playwright, baseURL }) => {
      const { locale, env } = BROWSER[lang]
      const browser = await playwright.chromium.launch({ args: [`--lang=${locale}`], env: { ...process.env, LANG: `${env}.UTF-8`, LANGUAGE: env } })
      const page = await browser.newPage({ baseURL, locale, viewport: { width, height: 900 } })
      const m = MESSAGES[lang]
      await mockApi(page, lang)

      await page.goto('/')
      await expect(page.getByRole('link', { name: NAMES[lang].portfolio })).toBeVisible()
      await expect(page.locator('canvas').first()).toBeVisible()
      await shoot(page, lang, 'overview', width)

      await page.goto('/depots/p')
      await page.getByRole('tab', { name: m.portfolio.positions }).click()
      await expect(page.getByRole('heading', { name: m.portfolio.positions })).toBeVisible()
      await page.getByRole('row', { name: /SYN/ }).first().locator('summary').click()
      await shoot(page, lang, 'portfolio', width)
      await page.getByRole('tab', { name: lang === 'de' ? 'Analyse' : 'Analysis' }).click()
      const panel = page.getByTestId('withdrawals')
      await expect(panel.getByTestId('withdrawal-total')).toContainText(m.portfolio.withdrawals.total)
      await page.getByLabel(m.portfolio.until).fill('2021-12-31')
      await page.getByLabel(m.portfolio.until).blur()
      await expect(page.getByTestId('risk')).toContainText(m.portfolio.risk.herfindahl)
      await page.getByRole('tab', { name: lang === 'de' ? 'Überblick' : 'Overview' }).click()
      await expect(page.getByTestId('plan')).toHaveCount(2)
      await expect(page.getByRole('alert')).toHaveCount(0)
      await page.getByRole('tab', { name: lang === 'de' ? 'Analyse' : 'Analysis' }).click()
      await shoot(page, lang, 'withdrawals', width, page.getByTestId('withdrawals'))

      await page.goto('/daten')
      await expect(page.getByText(m.errors.data.error.network)).toBeVisible()
      await expect(page.getByText(NAMES[lang].own).first()).toBeVisible()
      await shoot(page, lang, 'data', width)

      await page.goto('/einstellungen')
      await expect(page.getByRole('heading', { name: m.settings.storage.title })).toBeVisible()
      await expect(page.getByRole('cell', { name: new RegExp(lang === 'de' ? '^Direktbank' : '^Direct bank') })).toBeVisible()
      await expect(page.getByRole('alert')).toHaveCount(0)
      await shoot(page, lang, 'settings', width)
      await browser.close()
    })
  }
}
