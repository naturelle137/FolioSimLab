import { expect, test } from './test'
import { shotPath } from './screenshot'

// Run history on the data page (#417). The API is mocked (synthetic data); retries and late
// delivery are covered by backend/tests/test_outbox.py.
const run = (id: number, trigger: string, started_at: string, over: Record<string, unknown> = {}) =>
  ({ id, trigger, started_at, status: 'ok', attempt: 0, retry_pending: false, message: { status: 'sent' }, ...over })
const offline = { status: 'failed', message_key: 'notifications.unreachable' }
const runs = [
  run(6, 'daily', '2026-03-06T18:00:00', { status: 'failed', retry_pending: true, message: offline }),
  run(5, 'retry', '2026-03-05T18:05:00', { attempt: 1 }),
  run(4, 'daily', '2026-03-05T18:00:00', { status: 'failed', message: { ...offline, delivered_at: '2026-03-05T18:06:00' } }),
  run(3, 'catchup', '2026-03-04T08:12:00', { message: { status: 'skipped' } }),
  run(2, 'manual', '2026-03-03T12:00:00', { message: { ...offline, replaced: true } }),
  run(1, 'daily', '2026-03-02T18:00:00', { status: 'failed', message: { status: 'failed', message_key: 'notifications.bad_token' } }),
]

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`run history shows retries and late delivery (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'portfolio' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/language': { language: 'de' },
      '/api/update': { notice: null },
      '/api/instruments': [],
      '/api/data/update': { state: 'idle', total: 0, done: 0, current: null, errors: [] },
      '/api/data/status': { as_of: '2026-03-06', fx: [], fx_attribution: '', instruments: [], runs },
    }
    await page.route('**/api/**', (r) => {
      const body = responses[new URL(r.request().url()).pathname]
      return body === undefined ? r.fallback() : r.fulfill({ json: body })
    })
    await page.goto('/daten')
    const section = page.getByRole('region', { name: 'Letzte Läufe' })
    await expect(section.getByRole('row')).toHaveCount(runs.length + 1)
    const row = (n: number) => section.getByRole('row').nth(n)
    await expect(row(1)).toContainText('Wiederholung folgt')
    await expect(row(1)).toContainText('Nicht zugestellt: Telegram ist nicht erreichbar.')
    await expect(row(2)).toContainText('Wiederholung 1')
    await expect(row(3)).toContainText('Nachträglich zugestellt am 05.03.26, 18:06')
    await expect(row(4)).toContainText('Nichts zu senden')
    await expect(row(5)).toContainText('Durch neuere Nachricht ersetzt')
    await expect(row(6)).toContainText('Telegram lehnt den Token ab.')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    // The message column is in view without sideways scrolling.
    expect(await section.locator('.table-wrap').evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true)
    await section.screenshot({ path: shotPath(`run-history-${width}.png`) })
  })
}
