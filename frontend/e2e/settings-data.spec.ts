import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// The API is mocked (synthetic data); the backend contract is covered by backend/tests/test_settings.py.

const instrument = {
  instrument_id: 'SYN1', name: 'Synthetik Welt-ETF', state: 'ok', first_bar: '2015-01-02', last_bar: '2026-12-10',
  bar_count: 2900, staleness_days: 1, gaps: [], errors: [],
}
const stale = {
  instrument_id: 'SYN2', name: 'Synthetik Aktie AG', state: 'stale', first_bar: '2018-03-01', last_bar: '2026-10-01',
  bar_count: 2100, staleness_days: 71, gaps: [{ after: '2020-02-01', before: '2020-02-10', days: 9 }],
  errors: [{ provider: 'yahoo', occurred_at: '2026-12-10T08:00:00Z', message_key: 'data.error.network', detail: 'timeout' }],
}

async function mockApi(page: Page) {
  const s = {
    accepted: false,
    tax: { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
    updated: false,
    polls: 0,
  }
  const fee = (id: string, name: string, flat: string) => ({
    id, name, flat, percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0',
    savings_plan_percent: '0', free_savings_plans: true, is_example: true, venue_fee: '0',
    stock_savings_plan_flat: null, stock_savings_plan_percent: null, stock_reinvest_flat: null, stock_reinvest_percent: null,
  })
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const key = `${req.method()} ${path}`
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (key) {
      case 'GET /api/settings/disclaimer': return json({ accepted: s.accepted })
      case 'PUT /api/settings/disclaimer': s.accepted = true; return json({ accepted: true })
      case 'GET /api/settings/tax-profile': return json(s.tax)
      case 'PUT /api/settings/tax-profile': s.tax = req.postDataJSON(); return json(s.tax)
      case 'GET /api/settings/fee-profiles': return json([fee('neobroker', 'Neobroker', '1.00'), fee('direktbank', 'Direktbank', '4.90')])
      case 'GET /api/settings/storage': return json({ data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' })
      case 'GET /api/notifications': return json({ enabled: false, chat_id: '', events: ['daily_summary'], token_set: false, last_result: null })
      case 'GET /api/data/status':
        return json({ as_of: '2026-12-11', fx_attribution: 'Wechselkurse: Europäische Zentralbank', fx: [],
          instruments: s.updated ? [instrument, stale] : [] })
      case 'POST /api/data/update': return json({ state: 'running', total: 2, done: 0, current: 'SYN1', errors: [] }, 202)
      case 'GET /api/data/update':
        if (!s.updated && s.polls++ < 1) return json({ state: 'running', total: 2, done: 1, current: 'SYN2', errors: [] })
        if (s.polls > 0) s.updated = true
        return json({ state: s.polls > 0 ? 'done' : 'idle', total: 2, done: 2, current: null, errors: [] })
      default: return json({}, 404)
    }
  })
}

async function noOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
}

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`first run: disclaimer, tax profile, data update (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page)
    await page.goto('/')

    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    const box = (await dialog.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    expect(box.y + box.height).toBeLessThanOrEqual(height)
    await noOverflow(page)
    await page.screenshot({ path: shotPath(`disclaimer-${width}.png`) })
    await dialog.getByRole('button').click()
    await expect(dialog).toBeHidden()
    await page.reload()
    await expect(page.getByRole('heading', { name: 'Übersicht' })).toBeVisible()
    await expect(page.getByRole('dialog')).toBeHidden() // acceptance persisted

    await page.getByRole('link', { name: 'Einstellungen' }).click()
    await page.getByLabel('Kirchensteuer').selectOption('0.09')
    await page.getByLabel('Zusammenveranlagung').check()
    await page.getByRole('region', { name: 'Steuerprofil' }).getByRole('button', { name: 'Speichern' }).click()
    await expect(page.getByRole('region', { name: 'Steuerprofil' }).getByText('Gespeichert.')).toBeVisible()
    await page.getByRole('button', { name: 'Bearbeiten: Neobroker' }).click()
    await expect(page.getByRole('heading', { name: 'Bearbeiten' })).toBeVisible()
    await noOverflow(page)
    await page.screenshot({ path: shotPath(`settings-${width}.png`), fullPage: true })
    await page.reload()
    await expect(page.getByLabel('Kirchensteuer')).toHaveValue('0.09')
    await expect(page.getByLabel('Zusammenveranlagung')).toBeChecked()

    await page.getByRole('link', { name: 'Daten' }).click()
    await expect(page.getByText('Noch keine Daten')).toBeVisible()
    await page.getByRole('button', { name: 'Daten aktualisieren' }).click()
    await expect(page.getByText('Aktualisierung beendet: 2 von 2')).toBeVisible()
    const rows = page.locator('tbody tr')
    await expect(rows).toHaveCount(2)
    await expect(rows.nth(0)).toContainText('Aktuell')
    await expect(rows.nth(1)).toContainText('Veraltet')
    await expect(rows.nth(1)).toContainText('Netzwerkfehler')
    await noOverflow(page)
    await page.screenshot({ path: shotPath(`data-${width}.png`), fullPage: true })
  })
}
