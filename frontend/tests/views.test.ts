import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import DisclaimerDialog from '@/components/DisclaimerDialog.vue'
import DataView from '@/views/DataView.vue'
import SettingsView from '@/views/SettingsView.vue'
import { createAppI18n } from '@/i18n'

type Handler = (init?: RequestInit) => unknown
function stubApi(routes: Record<string, Handler>) {
  const calls: { url: string; method: string; body?: string }[] = []
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    const path = new URL(url).pathname
    const method = init?.method ?? 'GET'
    calls.push({ url: path, method, body: init?.body as string | undefined })
    const h = routes[`${method} ${path}`]
    if (!h) return { ok: false, status: 404, statusText: 'nf', json: async () => ({}) }
    return { ok: true, status: 200, statusText: 'ok', json: async () => h(init) }
  })
  return calls
}
const mountView = (c: object) => mount(c, { global: { plugins: [createAppI18n()] } })
afterEach(() => vi.unstubAllGlobals())

describe('disclaimer dialog', () => {
  it('shows until accepted, then PUTs acceptance and closes', async () => {
    const calls = stubApi({
      'GET /api/settings/disclaimer': () => ({ accepted: false }),
      'PUT /api/settings/disclaimer': () => ({ accepted: true }),
    })
    const w = mountView(DisclaimerDialog)
    await flushPromises()
    expect(w.find('[role=dialog]').text()).toContain('keine Anlageberatung')
    await w.find('button').trigger('click')
    await flushPromises()
    expect(w.find('[role=dialog]').exists()).toBe(false)
    expect(calls.map((c) => c.method)).toEqual(['GET', 'PUT'])
  })
  it('stays hidden when already accepted, and fails closed when the API is down', async () => {
    stubApi({ 'GET /api/settings/disclaimer': () => ({ accepted: true }) })
    const ok = mountView(DisclaimerDialog)
    await flushPromises()
    expect(ok.find('[role=dialog]').exists()).toBe(false)
    stubApi({})
    const down = mountView(DisclaimerDialog)
    await flushPromises()
    expect(down.find('[role=dialog]').exists()).toBe(true)
  })
})

describe('settings view', () => {
  const tax = { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' }
  const fee = { id: 'neobroker', name: 'Neobroker', flat: '1.00', percent: '0', minimum: '0', maximum: null,
    savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true }
  it('saves the tax profile with decimals as strings', async () => {
    const calls = stubApi({
      'GET /api/settings/tax-profile': () => tax,
      'GET /api/settings/fee-profiles': () => [fee],
      'GET /api/settings/storage': () => ({ data_dir: '/d', portable: false, portable_flag: 'portable.flag' }),
      'GET /api/notifications': () => ({ enabled: false, chat_id: '', events: [], token_set: false, last_result: null }),
      'PUT /api/settings/tax-profile': (i) => JSON.parse(i!.body as string),
    })
    const w = mountView(SettingsView)
    await flushPromises()
    expect(w.text()).toContain('Neobroker')
    expect(w.text()).toContain('portable.flag')
    await w.find('select').setValue('0.09')
    await w.find('input[type=checkbox]').setValue(true)
    await w.find('form').trigger('submit')
    await flushPromises()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(put.body!)).toEqual({ church_tax_rate: '0.09', joint: true, freistellungsauftrag_share: '1' })
    expect(w.text()).toContain('Gespeichert.')
  })
})

describe('data view', () => {
  it('renders the status table and the German state label', async () => {
    stubApi({
      'GET /api/data/status': () => ({
        as_of: '2026-01-02', fx_attribution: 'ECB',
        instruments: [{ instrument_id: 'X', name: 'Beispiel AG', state: 'stale', first_bar: '2020-01-01', last_bar: '2025-12-01',
          bar_count: 10, staleness_days: 32, gaps: [{ after: '2020-02-01', before: '2020-02-10', days: 9 }],
          errors: [{ provider: 'yahoo', occurred_at: 'x', message_key: 'data.error.network', detail: 'boom' }] }],
        fx: [],
      }),
      'GET /api/data/update': () => ({ state: 'idle', total: 0, done: 0, current: null, errors: [] }),
    })
    const w = mountView(DataView)
    await flushPromises()
    const row = w.find('tbody tr').text()
    expect(row).toContain('Beispiel AG')
    expect(row).toContain('Veraltet')
    expect(row).toContain('Netzwerkfehler')
  })
})
