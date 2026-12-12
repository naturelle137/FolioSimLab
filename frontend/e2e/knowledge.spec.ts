import { expect, test, type Page } from '@playwright/test'

// API mocked with synthetic data; the contract is covered by backend/tests/test_knowledge*.py.
const SHOTS = '../docs/pr-artifacts/agent-8965-126-knowledge-view-documents-extraction-'
const TEXT = 'Der Umsatz der Muster AG betrug EUR 1.234,5 Mio. im Geschäftsjahr 2023.'
const QUOTE = 'EUR 1.234,5 Mio.'
const SHA = 'c0ffee11'.repeat(8)
const START = TEXT.indexOf(QUOTE)

async function mockApi(page: Page, llm: 'ready' | 'not_configured') {
  const s = { docs: [] as object[], extracted: false, polls: 0 }
  const doc = { sha256: SHA, title: 'Geschäftsbericht 2023', entity_id: 'muster', available_at: '2024-03-01T00:00:00+00:00' }
  const fact = (o: object) => ({ unit: 'EUR', period: '2023', method: 'llm:qwen3:4b', section_ordinal: 1, char_start: START, char_end: START + QUOTE.length, quote: QUOTE, reason_key: null, ...o })
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const key = `${req.method()} ${url.pathname}`
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (key) {
      case 'GET /api/settings/disclaimer': return json({ accepted: true })
      case 'GET /api/llm/status':
        return json({ status: llm, provider: 'ollama', model: 'qwen3:4b', reason: llm === 'ready' ? null : 'llm.not_configured', allowed_models: [] })
      case 'GET /api/knowledge/documents': return json(s.docs)
      case 'POST /api/knowledge/documents':
        if (url.searchParams.get('filename')?.endsWith('.pdf')) return json({ detail: 'knowledge.pdf_not_supported' }, 422)
        s.docs = [doc]
        return json({ ...doc, created: true }, 201)
      case `GET /api/knowledge/documents/${SHA}`:
        return json({
          ...doc,
          sections: [
            { ordinal: 1, heading: 'Lagebericht', text: TEXT, char_start: 0, char_end: TEXT.length },
            { ordinal: 2, heading: 'Ausblick', text: 'Die Muster AG erwartet stabile Erlöse.', char_start: TEXT.length + 2, char_end: TEXT.length + 40 },
          ],
          facts: s.extracted
            ? [
              fact({ id: 'f1', field: 'revenue', value: '1234.5', status: 'accepted' }),
              fact({ id: 'f2', field: 'net_income', value: '99', quote: 'EUR 99 Mio.', char_start: 0, char_end: 11, status: 'rejected', reason_key: 'knowledge.quote_mismatch' }),
              fact({ id: 'f3', field: 'revenue', value: '1200', period: '2022', status: 'rejected', reason_key: 'knowledge.reject.xbrl_mismatch' }),
            ]
            : [],
        })
      case 'GET /api/knowledge/search':
        return json(url.searchParams.get('q') === 'Umsatz' ? [{ document_sha256: SHA, title: doc.title, entity_id: 'muster', section_ordinal: 1, heading: 'Lagebericht', snippet: 'Der [Umsatz] der Muster AG', char_start: 0, char_end: TEXT.length }] : [])
      case `POST /api/knowledge/documents/${SHA}/extract`:
        return json({ job_id: 'j1', portfolio_id: SHA, state: 'running', done_days: 0, total_days: 1, error_key: null, result: null }, 202)
      case 'GET /api/jobs/j1': {
        s.polls += 1
        if (s.polls < 3) return json({ job_id: 'j1', portfolio_id: SHA, state: 'running', done_days: 0, total_days: 1, error_key: null, result: null })
        s.extracted = true
        return json({ job_id: 'j1', portfolio_id: SHA, state: 'done', done_days: 1, total_days: 1, error_key: null, result: { accepted: 1, rejected: 2, duplicate: 0, invalid: 0 } })
      }
      default: return json({}, 404)
    }
  })
}

const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`knowledge: import, search, extraction, evidence (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page, 'ready')
    await page.goto('/wissen')
    await expect(page.getByRole('heading', { name: 'Wissen', level: 1 })).toBeVisible()
    await expect(page.getByText('Noch keine Dokumente')).toBeVisible()
    await page.screenshot({ path: `${SHOTS}/empty-${width}.png`, fullPage: true })

    // Import: a PDF is refused with a readable reason, then an HTML file is accepted.
    const form = page.getByRole('region', { name: 'Dokument importieren' })
    await form.getByLabel('Entität').fill('muster')
    await form.getByLabel('Veröffentlicht am').fill('2024-03-01T09:00')
    await form.getByLabel(/^Datei/).setInputFiles({ name: 'bericht.pdf', mimeType: 'application/pdf', buffer: Buffer.from('x') })
    await form.getByRole('button', { name: 'Importieren' }).click()
    await expect(form.getByRole('alert')).toContainText('PDF wird noch nicht unterstützt')
    await form.getByLabel(/^Datei/).setInputFiles({ name: 'bericht.html', mimeType: 'text/html', buffer: Buffer.from(`<p>${TEXT}</p>`) })
    await form.getByRole('button', { name: 'Importieren' }).click()
    await expect(form.getByRole('status')).toContainText('Importiert: Geschäftsbericht 2023')
    await expect(page.getByTestId('docs-table')).toContainText('c0ffee11')
    await expect(page.getByText('Noch keine Fakten')).toBeVisible()

    // Search jumps to the section with the hit.
    await page.getByRole('search').getByLabel('Suchbegriff').fill('Umsatz')
    await page.getByRole('search').getByRole('button', { name: 'Suchen' }).click()
    await expect(page.getByTestId('hits').locator('mark')).toHaveText('Umsatz')
    await page.getByTestId('hits').getByRole('button').click()
    await expect(page.locator('#section-1.focus')).toBeVisible()

    // Extraction with progress, then facts with highlighted evidence.
    await page.getByTestId('extract').click()
    await expect(page.getByRole('status').filter({ hasText: 'Extraktion läuft' })).toBeVisible()
    await expect(page.getByText('Extraktion beendet: 1 übernommen, 2 abgelehnt')).toBeVisible()
    const rows = page.getByTestId('facts-table').locator('tbody tr')
    await expect(rows).toHaveCount(3)
    await expect(rows.nth(1)).toContainText('Zitat steht nicht wörtlich an dieser Stelle.')
    await expect(rows.nth(2)).toContainText('Weicht von den XBRL-/EDGAR-Daten ab.')
    await rows.nth(0).getByRole('button').click()
    await expect(page.locator('mark.active')).toHaveText(QUOTE)
    await rows.nth(1).getByRole('button').click()
    await expect(page.getByTestId('quote-unmatched')).toContainText('EUR 99 Mio.')

    expect(await noOverflow(page)).toBe(true)
    // Every control stays inside its card (no overlap with the card border at 390 px).
    for (const card of await page.locator('section.card').all()) {
      const c = (await card.boundingBox())!
      for (const el of await card.locator('input, form button, .hit, .table-wrap').all()) {
        const b = await el.boundingBox()
        if (b) expect(b.x + b.width).toBeLessThanOrEqual(c.x + c.width + 0.5)
      }
    }
    await rows.nth(0).getByRole('button').click()
    await page.screenshot({ path: `${SHOTS}/facts-${width}.png`, fullPage: true })
  })

  test(`knowledge: extraction disabled with the LLM status (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page, 'not_configured')
    await page.goto('/wissen')
    const form = page.getByRole('region', { name: 'Dokument importieren' })
    await form.getByLabel('Entität').fill('muster')
    await form.getByLabel('Veröffentlicht am').fill('2024-03-01T09:00')
    await form.getByLabel(/^Datei/).setInputFiles({ name: 'bericht.html', mimeType: 'text/html', buffer: Buffer.from(TEXT) })
    await form.getByRole('button', { name: 'Importieren' }).click()
    await expect(page.getByTestId('extract')).toBeDisabled()
    await expect(page.getByTestId('extract-blocked')).toContainText('Nicht eingerichtet')
    await expect(page.getByRole('link', { name: 'Sprachmodell unter Einstellungen einrichten.' })).toBeVisible()
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: `${SHOTS}/llm-blocked-${width}.png`, fullPage: true })
  })
}
