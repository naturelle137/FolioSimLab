import { expect, test } from '@playwright/test'

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`shell renders without overflow (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await page.route('**/api/settings/disclaimer', (r) => r.fulfill({ json: { accepted: true } }))
    await page.goto('/')
    await expect(page.getByRole('link', { name: 'Depots' })).toBeVisible()
    await expect(page.getByText('Keine Anlageberatung', { exact: true })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const nav = await page.locator('nav').boundingBox()
    const main = await page.locator('main').boundingBox()
    expect(nav && main && (nav.y + nav.height <= main.y + 1 || nav.x + nav.width <= main.x + 1)).toBe(true)
    await page.screenshot({ path: `../docs/pr-artifacts/agent-8546-2-foundation-frontend-scaffold-with-i18n/shell-${width}.png`, fullPage: true })
  })
}
