import { expect, test } from './test'
import { shotPath } from './screenshot'

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`shell renders without overflow (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/language': { language: 'de' },
      '/api/settings/theme': { theme: 'light' },
      '/api/update': { notice: null },
      '/api/portfolios': [],
      '/api/data/status': { as_of: null, fx_attribution: '', fx: [], instruments: [] },
    }
    await page.route('**/api/**', (r) => {
      const body = responses[new URL(r.request().url()).pathname]
      return body === undefined ? r.fallback() : r.fulfill({ json: body })
    })
    await page.goto('/')
    await expect(page.getByRole('link', { name: 'Depots' })).toBeVisible()
    await expect(page.getByText('Keine Anlageberatung', { exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const nav = await page.locator('nav').boundingBox()
    const main = await page.locator('main').boundingBox()
    expect(nav && main && (nav.y + nav.height <= main.y + 1 || nav.x + nav.width <= main.x + 1)).toBe(true)
    await page.screenshot({ path: shotPath(`shell-${width}.png`), fullPage: true })
  })
}
