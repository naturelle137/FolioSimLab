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
    // Brand (#361): the header logo is loaded (not a broken image) and the tab icons are linked.
    const logo = page.locator('header').getByRole('img', { name: 'FolioSimLab-Logo' })
    await expect(logo).toBeVisible()
    expect(await logo.evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0)).toBe(true)
    expect(await logo.evaluate((i: HTMLImageElement) => i.src)).toContain('on-dark')
    for (const sel of ['link[rel=icon][type="image/svg+xml"]', 'link[rel=icon][sizes="32x32"]']) {
      const href = await page.locator(sel).getAttribute('href')
      const res = await page.request.get(new URL(href!, page.url()).toString())
      expect(res.ok(), sel).toBe(true)
    }
    await expect(page.getByText('Keine Anlageberatung', { exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const nav = await page.locator('nav').boundingBox()
    const main = await page.locator('main').boundingBox()
    expect(nav && main && (nav.y + nav.height <= main.y + 1 || nav.x + nav.width <= main.x + 1)).toBe(true)
    await page.screenshot({ path: shotPath(`shell-${width}.png`), fullPage: true })
  })
}

test('disclaimer dialog shows the logo', async ({ page }) => {
  await page.route('**/api/**', (r) => {
    const path = new URL(r.request().url()).pathname
    const body: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: false },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/language': { language: 'de' },
      '/api/update': { notice: null },
    }
    return body[path] === undefined ? r.fulfill({ json: [] }) : r.fulfill({ json: body[path] })
  })
  await page.goto('/')
  const logo = page.getByRole('dialog').getByTestId('brand-logo')
  await expect(logo).toBeVisible()
  expect(await logo.evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth > 0)).toBe(true)
  await page.screenshot({ path: shotPath('disclaimer-logo.png') })
})
