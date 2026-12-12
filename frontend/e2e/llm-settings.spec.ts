import { expect, test, type Page } from '@playwright/test'

// API mocked with synthetic data; the contract is covered by backend/tests/test_llm.py.
const SHOTS = '../docs/pr-artifacts/agent-8932-123-optional-local-llm-port-ollama-and-l'

const models = ['qwen3:4b', 'qwen3:8b', 'phi4-mini:3.8b'].map((id) => ({
  id, license: id.startsWith('phi') ? 'MIT' : 'Apache-2.0', source_url: `https://huggingface.co/example/${id}`, installed: id === 'qwen3:4b',
}))

async function mockApi(page: Page) {
  const s = { llm: { provider: 'none', endpoint: '', model: '' } }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (key) {
      case 'GET /api/settings/disclaimer': return json({ accepted: true })
      case 'GET /api/settings/tax-profile': return json({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
      case 'GET /api/settings/fee-profiles': return json([])
      case 'GET /api/settings/storage': return json({ data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' })
      case 'GET /api/notifications': return json({ enabled: false, chat_id: '', events: ['daily_summary'], token_set: false, last_result: null })
      case 'GET /api/settings/llm': return json(s.llm)
      case 'PUT /api/settings/llm': {
        const body = req.postDataJSON()
        if (body.endpoint.includes('example.com')) return json({ detail: 'llm.endpoint_not_local' }, 422)
        s.llm = body
        return json(s.llm)
      }
      case 'GET /api/llm/status': {
        const ready = s.llm.provider !== 'none' && s.llm.model === 'qwen3:4b'
        const status = s.llm.provider === 'none' || !s.llm.model ? 'not_configured' : ready ? 'ready' : 'model_missing'
        return json({
          status, provider: s.llm.provider, model: s.llm.model, reason: status === 'model_missing' ? 'llm.model_missing' : null,
          allowed_models: models.map((m) => ({ ...m, installed: status === 'not_configured' ? null : m.installed })),
        })
      }
      default: return json({}, 404)
    }
  })
}

for (const [name, width, height] of [['desktop', 1440, 900], ['mobile', 390, 844]] as const) {
  test(`settings: local LLM section (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await mockApi(page)
    await page.goto('/einstellungen')
    const section = page.getByRole('region', { name: 'Lokales Sprachmodell' })
    await expect(section).toBeVisible()
    await expect(section.getByTestId('llm-status')).toContainText('Nicht eingerichtet')
    await expect(section.locator('tbody tr')).toHaveCount(3)

    await section.getByRole('combobox', { name: /^Anbieter/ }).selectOption('ollama')
    await section.getByLabel('Adresse (nur lokal)').fill('http://example.com:11434')
    await section.getByRole('button', { name: 'Speichern' }).click()
    await expect(section.getByText('Nur lokale Adressen')).toBeVisible()

    await section.getByLabel('Adresse (nur lokal)').fill('')
    await section.getByRole('combobox', { name: /^Modell/ }).selectOption('qwen3:8b')
    await section.getByRole('button', { name: 'Speichern' }).click()
    await expect(section.getByTestId('llm-status')).toContainText('Modell fehlt')

    await section.getByRole('combobox', { name: /^Modell/ }).selectOption('qwen3:4b')
    await section.getByRole('button', { name: 'Speichern' }).click()
    await expect(section.getByTestId('llm-status')).toContainText('Bereit')
    await expect(section.locator('tbody tr').first()).toContainText('Ja')

    // No horizontal page overflow and the section stays inside the viewport.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    const box = (await section.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(width)
    await section.scrollIntoViewIfNeeded()
    await section.screenshot({ path: `${SHOTS}/llm-${width}.png` })
  })
}
