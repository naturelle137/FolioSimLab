import { expect, test } from './test'
import { chronos, linear } from '../tests/forecastFixture'
import { shotPath } from './screenshot'

// API mocked with a synthetic report; the contract is covered by backend/tests/test_research_api.py.

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`forecast view: intervals, coverage, gate, benchmark badge, empty state (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    let empty = false
    await page.route('**/api/**', async (route) => {
      const path = new URL(route.request().url()).pathname
      const json = (body: unknown) => route.fulfill({ json: body })
      if (path === '/api/settings/disclaimer') return json({ accepted: true })
      if (path === '/api/research/forecasts') return json({ reports: empty ? [] : [linear, chronos], unreadable: [] })
      if (path === '/api/research/reports') return json({ reports: [], unreadable: [] })
      return json(path.endsWith('models') || path.endsWith('benchmarks') ? [] : {})
    })
    await page.goto('/')
    await page.goto('/forschung')
    const view = page.getByTestId('forecast-view')
    await expect(view.getByRole('heading', { name: 'Quantilsprognose (Walk-forward)' })).toBeVisible()
    await expect(view).toContainText('keine Anlageberatung')
    await expect(page.getByTestId('gate-status')).toHaveText('nicht bestanden')
    await expect(page.getByTestId('coverage-table')).toContainText('79,5 %')
    const badge = page.getByTestId('pit-badge')
    await badge.scrollIntoViewIfNeeded()
    await expect(badge).toHaveText('nicht PIT-sauber')
    await expect(badge).toHaveAttribute('title', /nicht point-in-time-sauber/)
    await expect(page.locator('[data-testid=forecast-view] canvas')).toBeVisible()
    // layout: nothing wider than the viewport; chart and tables stay inside the card without overlapping
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const card = (await view.boundingBox())!
    const parts = await Promise.all(['.chart', '[data-testid=coverage-table]', '[data-testid=chronos-table]'].map((s) => view.locator(s).locator('xpath=ancestor-or-self::*[self::div][1]').first().boundingBox()))
    let prevBottom = -Infinity
    for (const b of parts.map((p) => p!)) {
      expect(b.x).toBeGreaterThanOrEqual(card.x)
      expect(b.x + b.width).toBeLessThanOrEqual(card.x + card.width + 1)
      expect(b.y).toBeGreaterThanOrEqual(prevBottom - 1)
      prevBottom = b.y + b.height
    }
    await view.screenshot({ path: shotPath(`forecast-${width}.png`) })

    empty = true
    await page.reload()
    await expect(page.getByTestId('forecast-empty')).toContainText('Noch kein Prognoselauf')
    await expect(page.getByTestId('forecast-empty')).not.toContainText('foliosimlab')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await page.getByTestId('forecast-view').screenshot({ path: shotPath(`forecast-empty-${width}.png`) })
  })
}
