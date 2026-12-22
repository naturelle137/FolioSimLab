import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// The API is mocked (synthetic data); the backend contract is covered by backend/tests/test_settings.py.
const THEMES = ['light', 'dark', 'hc-light', 'hc-dark'] as const
// --color-bg per theme (frontend/src/theme/*.css)
const BG: Record<string, string> = { light: 'rgb(245, 247, 250)', dark: 'rgb(11, 16, 32)', 'hc-light': 'rgb(255, 255, 255)', 'hc-dark': 'rgb(0, 0, 0)' }

const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
const model = {
  model_id: 'syn-ridge', version: 2, kind: 'ridge', status: 'champion', training_start: '2015-01-01',
  training_end: '2019-12-31', benchmark_id: 'syn-world', feature_set_id: 'syn-features-1', metrics: { ic: '0.0312', hit_rate: '0.5400' },
}

async function mockApi(page: Page, saved: { theme: string }) {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    if (path === '/api/settings/theme') {
      if (req.method() === 'PUT') saved.theme = req.postDataJSON().theme
      return json(saved)
    }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/portfolios': [portfolio],
      '/api/data/status': { instruments: [] },
      '/api/portfolios/p/performance': {
        metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' },
        valuations: [{ day: '2021-06-03', value: '1500', flags: [] }, { day: '2021-06-04', value: '1600', flags: [] }],
        series: [],
      },
      '/api/compare': { portfolios: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
      '/api/research/models': [model],
      '/api/research/benchmarks': [],
      '/api/research/reports': { reports: [], unreadable: [] },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/settings/storage': { data_dir: '/synthetic', portable: false, portable_flag: 'portable.flag' },
      '/api/notifications': { enabled: false, chat_id: '', events: [], token_set: false, last_result: null },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}

const theme = (page: Page) => page.evaluate(() => document.documentElement.getAttribute('data-theme'))

test('switching the theme applies tokens, persists across reload and redraws the chart', async ({ page }) => {
  const saved = { theme: 'system' }
  await mockApi(page, saved)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/einstellungen')
  const select = page.getByLabel('Farbschema')
  for (const t of THEMES) {
    await select.selectOption(t)
    await expect.poll(() => theme(page)).toBe(t)
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe(BG[t])
    expect(saved.theme).toBe(t)
  }
  await page.reload()
  await expect(page.getByLabel('Farbschema')).toHaveValue('hc-dark')
  expect(await theme(page)).toBe('hc-dark')

  // chart: the canvas is redrawn with the new tokens after a switch
  await page.getByRole('link', { name: 'Depots' }).click()
  await page.getByRole('link', { name: 'Synthetisches Depot' }).click()
  const canvas = page.locator('main canvas').first()
  await expect(canvas).toBeVisible()
  const pixels = () => canvas.evaluate((c: HTMLCanvasElement) => c.toDataURL())
  const before = await pixels()
  await page.getByRole('link', { name: 'Einstellungen' }).click()
  await page.getByLabel('Farbschema').selectOption('light')
  await page.getByRole('link', { name: 'Depots' }).click()
  await page.getByRole('link', { name: 'Synthetisches Depot' }).click()
  await expect(page.locator('main canvas').first()).toBeVisible()
  expect(await pixels()).not.toBe(before)
})

test('system follows prefers-color-scheme and prefers-contrast live', async ({ page }) => {
  await mockApi(page, { theme: 'system' })
  await page.emulateMedia({ colorScheme: 'light', contrast: 'no-preference' })
  await page.goto('/')
  expect(await theme(page)).toBe('light')
  await page.emulateMedia({ colorScheme: 'dark' })
  await expect.poll(() => theme(page)).toBe('dark')
  await page.emulateMedia({ contrast: 'more' })
  await expect.poll(() => theme(page)).toBe('hc-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  await expect.poll(() => theme(page)).toBe('hc-light')
})

for (const [width, height, themes] of [[1440, 900, THEMES], [390, 844, ['dark']]] as const) {
  for (const t of themes) {
    test(`views in ${t} at ${width}px: no overflow, screenshots`, async ({ page }) => {
      await mockApi(page, { theme: t })
      await page.addInitScript(() => localStorage.setItem('foliosimlab.lab.enabled', '1'))
      await page.setViewportSize({ width, height })
      await page.goto('/')
      await expect.poll(() => theme(page)).toBe(t)
      const views: [string, string][] = [['Depots', 'portfolio'], ['Labor', 'research'], ['Einstellungen', 'settings']]
      for (const [link, name] of views) {
        await page.getByRole('link', { name: link, exact: true }).click()
        if (name === 'portfolio') {
          await page.getByRole('link', { name: 'Synthetisches Depot' }).click()
          await expect(page.locator('main canvas').first()).toBeVisible()
        }
        if (name === 'research') await expect(page.getByRole('row', { name: /syn-ridge 2/ })).toBeVisible()
        if (name === 'settings') await expect(page.getByLabel('Farbschema')).toHaveValue(t)
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
        await page.screenshot({ path: shotPath(`${name}-${t}-${width}.png`), fullPage: true })
      }
    })
  }
}
