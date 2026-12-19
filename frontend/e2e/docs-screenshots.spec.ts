import { expect, test, type Locator, type Page } from '@playwright/test'
import de from '../src/locales/de.json' with { type: 'json' }
import en from '../src/locales/en.json' with { type: 'json' }
import { withdrawalReport } from './fixtures/withdrawal-report'
import { shotPath } from './screenshot'

// Screenshots of the English UI for docs/user-guide.en.md and README.en.md. The API is mocked with
// the same synthetic data as behind the German screenshots; no real market data. To update the
// guide images (the 390 px set is only evidence, so it is filtered out):
//   E2E_SCREENSHOT_DIR=../docs/screenshots pnpm e2e docs-screenshots -g "1440px|German"
// (PowerShell: set $env:E2E_SCREENSHOT_DIR first.)

const portfolio = { portfolio_id: 'p', name: 'Synthetic portfolio', config: { strategy: { kind: 'passive' }, fee_profile: { name: 'Neobroker', flat: '0', percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
const instrument = { instrument_id: 'SYN1', name: 'Synthetic World ETF', state: 'ok', first_bar: '2015-01-02', last_bar: '2026-12-10', bar_count: 2900, staleness_days: 1, gaps: [], errors: [] }
const stale = {
  instrument_id: 'SYN2', name: 'Synthetic Stock AG', state: 'stale', first_bar: '2018-03-01', last_bar: '2026-10-01',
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

async function mockApi(page: Page) {
  const responses: Record<string, unknown> = {
    'GET /api/settings/language': { language: 'en' },
    'GET /api/settings/disclaimer': { accepted: true },
    'GET /api/settings/tax-profile': { church_tax_rate: '0.09', joint: true, freistellungsauftrag_share: '1' },
    'GET /api/settings/fee-profiles': [fee('neobroker', 'Neobroker', '1.00'), fee('direktbank', 'Direct bank', '4.90')],
    'GET /api/settings/storage': { data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' },
    'GET /api/settings/update-check': { enabled: false },
    'GET /api/settings/onboarding': { status: 'done', step: 'portfolio' },
    'GET /api/settings/llm': { provider: 'none', endpoint: '', model: '' },
    'GET /api/llm/status': { status: 'not_configured', provider: 'none', model: '', reason: null, allowed_models: [] },
    'GET /api/update': { notice: null },
    'GET /api/notifications': { enabled: false, chat_id: '', events: ['daily_summary'], token_set: false, last_result: null },
    'GET /api/data/status': { as_of: '2026-12-11', fx_attribution: 'ECB', fx: [], instruments: [instrument, stale] },
    'GET /api/data/update': { state: 'done', total: 2, done: 2, current: null, errors: [] },
    'GET /api/portfolios': [portfolio],
    'GET /api/portfolios/p/performance': { metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, valuations: [{ day: '2021-06-04', value: '1600', flags: ['vorabpauschale_not_modelled'] }], series: [{ day: '2021-06-04', value: '1' }] },
    'GET /api/compare': { portfolios: [{ portfolio_id: 'p', series: [{ day: '2021-06-04', value: '1' }] }] },
    'GET /api/portfolios/p/holdings': [{ instrument_id: 'SYN', quantity: '160', cost: '1500', value: '1600', pnl: '100', weight: '1', price_status: 'ok', lots: [{ id: 1, acquired_at: '2021-01-01T00:00:00Z', quantity: '160', cost: '1500', currency: 'EUR' }] }],
    'GET /api/portfolios/p/journal': [{ sequence: 2, event_time: '2021-01-02T00:00:00Z', type: 'Buy', payload: { instrument: 'SYN' } }],
    'GET /api/portfolios/p/decisions': [{ id: '1', config_version: 1, day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: 'taxable_sell_avoided', payload: { alternatives: [{ action: 'sell', instrument_id: 'SYN', excess: '12.5', reason_key: 'taxable_sell_avoided' }] } }],
    'GET /api/portfolios/p/withdrawals': withdrawalReport,
    'GET /api/portfolios/p/risk': risk,
    'GET /api/portfolios/p/savings-plans': { savings_amount: '100', savings_day: 1, versions: [] },
  }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    await route.fulfill({ json: responses[key] ?? {}, status: key in responses ? 200 : 404 })
  })
}

async function shoot(page: Page, name: string, width: number, element?: Locator) {
  await expect(page.getByRole('navigation', { name: en.nav.label })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `overflow in ${name}`).toBe(true)
  const file = width === 1440 ? `en/${name}.png` : `narrow/${name}-${width}.png`
  const options = { path: shotPath(file, ''), animations: 'disabled' as const }
  if (element) await element.screenshot(options)
  else await page.screenshot({ ...options, fullPage: true })
}

// The native date field follows the browser's own language, not only the context locale.
test.use({ locale: 'en-GB', launchOptions: { args: ['--lang=en-GB'], env: { ...process.env, LANG: 'en_GB.UTF-8', LANGUAGE: 'en_GB' } } })

for (const width of [1440, 390]) {
  test(`English documentation screenshots at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await mockApi(page)

    await page.goto('/')
    await expect(page.getByRole('link', { name: portfolio.name })).toBeVisible()
    await expect(page.locator('canvas').first()).toBeVisible()
    await shoot(page, 'overview', width)

    await page.goto('/depots/p')
    await expect(page.getByRole('heading', { name: en.portfolio.positions })).toBeVisible()
    await page.getByRole('row', { name: /SYN/ }).first().locator('summary').click()
    const panel = page.getByTestId('withdrawals')
    await expect(panel.getByTestId('withdrawal-total')).toContainText(en.portfolio.withdrawals.total)
    await page.getByLabel(en.portfolio.until).fill('2021-12-31')
    await page.getByLabel(en.portfolio.until).blur()
    await expect(page.getByTestId('risk')).toContainText(en.portfolio.risk.herfindahl)
    await expect(page.getByRole('alert')).toHaveCount(0)
    await shoot(page, 'portfolio', width)
    await shoot(page, 'withdrawals', width, panel)

    await page.goto('/daten')
    await expect(page.getByText(en.errors.data.error.network)).toBeVisible()
    await shoot(page, 'data', width)

    await page.goto('/einstellungen')
    await expect(page.getByRole('heading', { name: en.settings.storage.title })).toBeVisible()
    await expect(page.getByRole('cell', { name: 'Direct bank (example)' })).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
    await shoot(page, 'settings', width)
  })
}

test('German withdrawal report screenshot for the German guide', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await mockApi(page)
  await page.route('**/api/settings/language', (route) => route.fulfill({ json: { language: 'de' } }))
  await page.goto('/depots/p')
  const panel = page.getByTestId('withdrawals')
  await expect(panel.getByTestId('withdrawal-total')).toContainText(de.portfolio.withdrawals.total)
  await panel.screenshot({ path: shotPath('withdrawals.png', ''), animations: 'disabled' })
})
