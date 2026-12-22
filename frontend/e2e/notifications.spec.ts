import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// The API is mocked (synthetic data); the backend contract is covered by backend/tests/test_notifications.py.

async function mockApi(page: Page) {
  const s = {
    n: { enabled: false, chat_id: '', events: ['daily_summary', 'weekly_digest', 'new_decision', 'data_problem'], weekly_weekday: 4, token_set: false,
      quiet_pct: '1', stale_days: 3, depots: null as null | string[],
      portfolios: [{ id: 'p1', name: 'Mein Depot' }, { id: 'p2', name: 'Sparplan Welt' }],
      last_result: null as null | { status: string; message_key?: string } },
    puts: [] as Record<string, unknown>[],
    testStatus: 200,
  }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (key) {
      case 'GET /api/settings/disclaimer': return json({ accepted: true })
      case 'GET /api/settings/tax-profile': return json({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
      case 'GET /api/settings/fee-profiles': return json([])
      case 'GET /api/settings/storage': return json({ data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' })
      case 'GET /api/notifications': return json(s.n)
      case 'PUT /api/notifications': {
        const b = req.postDataJSON()
        s.puts.push(b)
        s.n = { ...s.n, enabled: b.enabled, chat_id: b.chat_id, events: b.events, weekly_weekday: b.weekly_weekday, quiet_pct: b.quiet_pct, stale_days: b.stale_days, depots: b.depots,
          token_set: b.token === '' ? false : b.token ? true : s.n.token_set }
        return json(s.n)
      }
      case 'GET /api/notifications/preview': {
        const weekly = new URL(req.url()).searchParams.get('kind') === 'weekly'
        return json({ text: weekly
          ? 'Wochenbericht Depot „Beispiel“ – Stand 07.03.2024\nWoche: +3.100,00 € (+25,83 %)\nSimulation, keine Anlageberatung.'
          : 'Depot „Beispiel“ – Stand 07.03.2024\nWert: 15.100,00 €\nSimulation, keine Anlageberatung.' })
      }
      case 'POST /api/notifications/test':
        if (s.testStatus === 200) return json({ status: 'sent' })
        s.n.last_result = { status: 'failed', message_key: 'notifications.bad_token' }
        return route.fulfill({ status: s.testStatus, json: { detail: 'notifications.bad_token' } })
      default: return json({}, 404)
    }
  })
  return s
}

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`telegram notifications: enable, test message (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const s = await mockApi(page)
    await page.goto('/einstellungen')
    const section = page.getByRole('region', { name: 'Telegram-Benachrichtigungen' })
    await expect(section).toBeVisible()
    await expect(section.getByLabel('Benachrichtigungen aktivieren')).not.toBeChecked() // off by default

    await section.getByLabel('Benachrichtigungen aktivieren').check()
    await section.getByLabel('Bot-Token').fill('123456789:ABCdefGhIJKlmNoPQRsTUVwxyz0123456789')
    await section.getByLabel('Chat-ID').fill('42')
    await section.getByLabel('Neue Entscheidung').uncheck()
    await section.getByRole('checkbox', { name: 'Wochenbericht', exact: true }).check()
    await section.getByLabel('Wochenbericht nach dem letzten Handelstag').selectOption('3')
    await expect(section.getByTestId('notify-preview')).toContainText('Wert: 15.100,00 €')
    await section.getByRole('radio', { name: 'Wochenbericht' }).check() // preview toggle
    await expect(section.getByTestId('notify-preview')).toContainText('Wochenbericht Depot „Beispiel“')
    await section.getByRole('button', { name: 'Testnachricht senden' }).click()
    await expect(section.getByText('Testnachricht gesendet.')).toBeVisible()
    expect(s.puts[0]).toMatchObject({ enabled: true, chat_id: '42', events: ['daily_summary', 'weekly_digest', 'data_problem'], weekly_weekday: 3 })
    await section.getByLabel('Sparplan Welt').uncheck() // per-depot opt-in
    await section.getByLabel('Ruhige Tage: Schwelle der Tagesänderung (%)').fill('2,5')
    await section.getByLabel('Veralteter Kurs nach (Handelstagen)').fill('5')
    await section.getByRole('button', { name: 'Testnachricht senden' }).click()
    await expect(section.getByText('Testnachricht gesendet.')).toBeVisible()
    expect(s.puts[1]).toMatchObject({
      enabled: true, chat_id: '42', events: ['daily_summary', 'weekly_digest', 'data_problem'],
      depots: ['p1'], quiet_pct: '2.5', stale_days: 5,
    })
    await expect(section.getByLabel('Bot-Token')).toHaveValue('') // the token is never read back
    await expect(section.getByText('Ein Token ist gespeichert')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const box = (await section.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    await section.scrollIntoViewIfNeeded()
    await page.screenshot({ path: shotPath(`notifications-${width}.png`), fullPage: true })

    s.testStatus = 502
    await section.getByRole('button', { name: 'Testnachricht senden' }).click()
    await expect(section.getByRole('status').first()).toContainText('Telegram lehnt den Token ab.')

    await section.getByRole('button', { name: 'Token entfernen' }).click()
    await expect(section.getByText('Noch kein Token gespeichert.')).toBeVisible()
  })
}
