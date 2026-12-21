import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// API mocked with synthetic data; the contract is covered by backend/tests/test_updater.py and
// test_updatecheck.py (fake release server, checksums, swap, rollback).

interface Mock {
  enabled: boolean
  auto: boolean
  dismissed: boolean
  installable: boolean
  manualReason: string | null
  phase: string
  error: { key: string; detail: string } | null
  last: { ok: boolean; version: string; key: string; detail: string; at: string } | null
  previous: { version: string } | null
  running: string
  statusCalls: number
  restarted: boolean
  installed: number
  rolledBack: number
  put: unknown[]
}

function fresh(over: Partial<Mock> = {}): Mock {
  return {
    enabled: false, auto: false, dismissed: false, installable: true, manualReason: null,
    phase: 'idle', error: null, last: null, previous: null, running: '1.2.9',
    statusCalls: 0, restarted: false, installed: 0, rolledBack: 0, put: [], ...over,
  }
}

async function mockApi(page: Page, s: Mock) {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    const status = () => ({
      running: s.restarted ? '1.3.0' : s.running, phase: s.phase, version: '1.3.0', error: s.error, last: s.last,
      previous: s.previous, installable: s.installable, manual_reason: s.manualReason,
    })
    switch (key) {
      case 'GET /api/settings/disclaimer': return json({ accepted: true })
      case 'GET /api/update':
        return json({ last: s.last, notice: s.dismissed || s.restarted ? null : {
          version: '1.3.0',
          url: 'https://github.com/naturelle137/FolioSimLab/releases/tag/v1.3.0',
          notes: '- Example change one\n- Example change two\n- Example change three',
          installable: s.installable, manual_reason: s.manualReason,
        } })
      case 'POST /api/update/dismiss': s.dismissed = true; return json({ notice: null })
      case 'GET /api/update/status': s.statusCalls++; return json(status())
      case 'POST /api/update/install':
        s.installed++
        s.phase = 'downloading'
        return json(status(), 202)
      case 'POST /api/update/rollback':
        s.rolledBack++
        s.phase = 'restarting'
        return json(status(), 202)
      case 'POST /api/update/acknowledge': s.last = null; s.error = null; s.phase = 'idle'; return json(status())
      case 'GET /api/health': return json({ version: s.restarted ? '1.3.0' : s.running, data_dir: '/x' })
      case 'GET /api/settings/update-check': return json({ enabled: s.enabled, auto_install: s.auto })
      case 'PUT /api/settings/update-check': {
        const b = req.postDataJSON()
        s.put.push(b)
        s.enabled = b.enabled
        s.auto = b.enabled && b.auto_install
        return json({ enabled: s.enabled, auto_install: s.auto })
      }
      case 'GET /api/settings/tax-profile': return json({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
      case 'GET /api/settings/fee-profiles': return json([])
      case 'GET /api/settings/storage': return json({ data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' })
      case 'GET /api/notifications': return json({ enabled: false, chat_id: '', events: [], token_set: false, last_result: null })
      default: return route.fulfill({ status: 404, json: {} })
    }
  })
}

async function noOverflow(page: Page, width: number) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  const nb = (await page.getByTestId('update-notice').boundingBox())!
  expect(nb.x).toBeGreaterThanOrEqual(0)
  expect(nb.x + nb.width).toBeLessThanOrEqual(width)
}

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`update notice and settings (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const s = fresh({ previous: { version: '1.2.9' }, running: '1.3.0', last: null })
    await mockApi(page, s)
    await page.goto('/einstellungen')
    const notice = page.getByTestId('update-notice')
    await expect(notice).toContainText('Version 1.3.0 verfügbar')
    await expect(notice.getByText('Example change two')).toBeVisible()
    await expect(notice.getByRole('link', { name: 'Zur Release-Seite' })).toBeVisible()
    await expect(notice.getByRole('button', { name: 'Jetzt aktualisieren' })).toBeVisible()
    // Layout: inside the viewport, above the page heading, no overflow.
    const nb = (await notice.boundingBox())!
    const h1 = (await page.locator('main h1').boundingBox())!
    expect(nb.y + nb.height).toBeLessThanOrEqual(h1.y)
    await noOverflow(page, width)
    await page.screenshot({ path: shotPath(`notice-${width}.png`) })

    const section = page.getByRole('region', { name: 'Update' })
    const check = section.getByRole('checkbox', { name: /Nach Updates suchen/ })
    const auto = section.getByRole('checkbox', { name: /automatisch installieren/ })
    await expect(check).not.toBeChecked() // never pre-ticked
    await expect(auto).not.toBeChecked()
    await expect(auto).toBeDisabled() // needs the check
    await check.check()
    await auto.check()
    await section.getByRole('button', { name: 'Speichern' }).click()
    await expect(section.getByText('Gespeichert.')).toBeVisible()
    expect(s.put).toEqual([{ enabled: true, auto_install: true }])
    await expect(section.getByTestId('update-running')).toContainText('1.3.0')
    await expect(section.getByRole('button', { name: 'Zurück zur vorherigen Version' })).toBeVisible()
    await section.scrollIntoViewIfNeeded()
    await section.screenshot({ path: shotPath(`setting-${width}.png`) })

    await notice.getByRole('button', { name: 'Hinweis schließen' }).click()
    await expect(notice).toHaveCount(0)
  })

  test(`one click installs, shows progress and the new version (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const s = fresh({ enabled: true })
    await mockApi(page, s)
    await page.goto('/')
    const notice = page.getByTestId('update-notice')
    await notice.getByRole('button', { name: 'Jetzt aktualisieren' }).click()
    await expect(page.getByTestId('update-progress')).toContainText('heruntergeladen')
    await expect(notice.getByRole('button', { name: 'Jetzt aktualisieren' })).toBeDisabled()
    await noOverflow(page, width)
    await page.screenshot({ path: shotPath(`install-progress-${width}.png`) })
    // the server announces its restart, goes away and comes back as the new version
    s.phase = 'restarting'
    await expect(page.getByTestId('update-progress')).toContainText('startet neu')
    s.restarted = true
    s.phase = 'idle'
    s.last = { ok: true, version: '1.3.0', key: 'updated', detail: '1.2.9', at: '2026-12-21T10:00:00+00:00' }
    s.previous = { version: '1.2.9' }
    await expect(page.getByTestId('update-last')).toContainText('auf Version 1.3.0 aktualisiert', { timeout: 15_000 })
    await expect(notice.getByRole('button', { name: 'Jetzt aktualisieren' })).toHaveCount(0)
    await page.screenshot({ path: shotPath(`install-done-${width}.png`) })
    await page.getByTestId('update-notice').getByRole('button', { name: 'Hinweis schließen' }).click()
    await expect(notice).toHaveCount(0)
  })

  test(`a failed update says why and keeps the old version (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const s = fresh({ enabled: true })
    await mockApi(page, s)
    await page.goto('/')
    await page.getByRole('button', { name: 'Jetzt aktualisieren' }).click()
    s.phase = 'failed'
    s.error = { key: 'checksum_mismatch', detail: 'FolioSimLab-1.3.0-linux-x64.tar.gz' }
    const err = page.getByTestId('update-error')
    await expect(err).toContainText('Prüfsumme des Downloads stimmt nicht')
    await expect(err).toContainText('bisherige Version läuft unverändert weiter')
    await expect(page.getByRole('button', { name: 'Jetzt aktualisieren' })).toBeEnabled() // retry possible
    await noOverflow(page, width)
    await page.screenshot({ path: shotPath(`install-failed-${width}.png`) })
  })

  test(`installer and dmg installs get a link and the manual steps (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page, fresh({ installable: false, manualReason: 'installer' }))
    await page.goto('/')
    const notice = page.getByTestId('update-notice')
    await expect(notice).toContainText('Windows-Installer')
    await expect(notice.getByRole('button', { name: 'Jetzt aktualisieren' })).toHaveCount(0)
    await expect(notice.getByRole('link', { name: 'Zur Release-Seite' })).toBeVisible()
    await noOverflow(page, width)
    await page.screenshot({ path: shotPath(`install-manual-${width}.png`) })
  })
}

test('rollback asks first, then returns to the previous version', async ({ page }) => {
  const s = fresh({ previous: { version: '1.2.9' }, running: '1.3.0' })
  await mockApi(page, s)
  page.on('dialog', (d) => void d.accept())
  await page.goto('/einstellungen')
  await page.getByRole('button', { name: 'Zurück zur vorherigen Version' }).click()
  await expect.poll(() => s.rolledBack).toBe(1)
})

test('a result after a restart is shown once and can be closed', async ({ page }) => {
  const s = fresh({
    dismissed: true,
    last: { ok: false, version: '1.3.0', key: 'startup_failed', detail: 'back to 1.2.9', at: '2026-12-21T10:00:00+00:00' },
  })
  await mockApi(page, s)
  await page.goto('/')
  await expect(page.getByTestId('update-last')).toContainText('nicht gestartet')
  await page.getByTestId('update-notice').getByRole('button', { name: 'Hinweis schließen' }).click()
  await expect(page.getByTestId('update-notice')).toHaveCount(0)
})
