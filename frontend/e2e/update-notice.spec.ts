import { expect, test, type Page } from '@playwright/test'

// API mocked with synthetic data; the contract is covered by backend/tests/test_updatecheck.py.
const SHOTS = '../docs/pr-artifacts/agent-8973-139-opt-in-update-check-against-github-r'

async function mockApi(page: Page) {
  const s = { enabled: false, dismissed: false }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    const json = (body: unknown) => route.fulfill({ json: body })
    switch (key) {
      case 'GET /api/settings/disclaimer': return json({ accepted: true })
      case 'GET /api/update':
        return json({ notice: s.dismissed ? null : {
          version: '0.8.0-alpha',
          url: 'https://github.com/naturelle137/FolioSimLab/releases/tag/v0.8.0-alpha',
          notes: '- Example change one\n- Example change two\n- Example change three',
        } })
      case 'POST /api/update/dismiss': s.dismissed = true; return json({ notice: null })
      case 'GET /api/settings/update-check': return json({ enabled: s.enabled })
      case 'PUT /api/settings/update-check': s.enabled = req.postDataJSON().enabled; return json({ enabled: s.enabled })
      case 'GET /api/settings/tax-profile': return json({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
      case 'GET /api/settings/fee-profiles': return json([])
      case 'GET /api/settings/storage': return json({ data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' })
      case 'GET /api/notifications': return json({ enabled: false, chat_id: '', events: [], token_set: false, last_result: null })
      default: return route.fulfill({ status: 404, json: {} })
    }
  })
}

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`update notice and setting (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page)
    await page.goto('/einstellungen')
    const notice = page.getByTestId('update-notice')
    await expect(notice).toContainText('0.8.0-alpha')
    await expect(notice.getByRole('link', { name: 'Zur Release-Seite' })).toBeVisible()
    // Layout: inside the viewport, above the page heading, no overflow.
    const nb = (await notice.boundingBox())!
    const h1 = (await page.locator('main h1').boundingBox())!
    expect(nb.x).toBeGreaterThanOrEqual(0)
    expect(nb.x + nb.width).toBeLessThanOrEqual(width)
    expect(nb.y + nb.height).toBeLessThanOrEqual(h1.y)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await page.screenshot({ path: `${SHOTS}/notice-${width}.png` })

    const section = page.getByRole('region', { name: 'Update-Prüfung' })
    const box = section.getByRole('checkbox')
    await expect(box).not.toBeChecked() // never pre-ticked
    await box.check()
    await section.getByRole('button', { name: 'Speichern' }).click()
    await expect(section.getByText('Gespeichert.')).toBeVisible()
    await section.scrollIntoViewIfNeeded()
    await section.screenshot({ path: `${SHOTS}/setting-${width}.png` })

    await notice.getByRole('button', { name: 'Hinweis schließen' }).click()
    await expect(notice).toHaveCount(0)
  })
}
