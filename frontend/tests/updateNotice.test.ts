import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UpdateNotice from '@/components/UpdateNotice.vue'
import SettingsView from '@/views/SettingsView.vue'
import { createAppI18n } from '@/i18n'

const calls: { url: string; method: string; body?: string }[] = []
function stub(routes: Record<string, unknown>) {
  calls.length = 0
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    const path = new URL(url).pathname
    calls.push({ url: path, method, body: init?.body as string | undefined })
    const body = routes[`${method} ${path}`]
    if (body === undefined) return { ok: false, status: 404, statusText: 'nf', json: async () => ({}) }
    return { ok: true, status: 200, statusText: 'ok', json: async () => body }
  })
}
const mountC = (c: object) => mount(c, { global: { plugins: [createAppI18n()] } })
afterEach(() => vi.unstubAllGlobals())

const notice = { version: '0.8.0-alpha', url: 'https://github.com/naturelle137/FolioSimLab/releases/tag/v0.8.0-alpha', notes: 'Neu: X' }

describe('update notice', () => {
  it('shows version, notes and release link, and dismisses', async () => {
    stub({ 'GET /api/update': { notice }, 'POST /api/update/dismiss': { notice: null } })
    const w = mountC(UpdateNotice)
    await flushPromises()
    expect(w.text()).toContain('0.8.0-alpha')
    expect(w.text()).toContain('Neu: X')
    expect(w.find('a').attributes('href')).toBe(notice.url)
    await w.find('button').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid=update-notice]').exists()).toBe(false)
    expect(calls.some((c) => c.method === 'POST' && c.url === '/api/update/dismiss')).toBe(true)
  })
  it('renders nothing without a notice or when the API fails', async () => {
    stub({ 'GET /api/update': { notice: null } })
    const w = mountC(UpdateNotice)
    await flushPromises()
    expect(w.find('aside').exists()).toBe(false)
    stub({})
    const w2 = mountC(UpdateNotice)
    await flushPromises()
    expect(w2.find('aside').exists()).toBe(false)
  })
})

describe('update check setting', () => {
  it('is unticked by default and saves only on request', async () => {
    stub({
      'GET /api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      'GET /api/settings/fee-profiles': [],
      'GET /api/settings/storage': { data_dir: '/d', portable: false, portable_flag: 'portable.flag' },
      'GET /api/notifications': { enabled: false, chat_id: '', events: [], token_set: false, last_result: null },
      'GET /api/settings/update-check': { enabled: false },
      'PUT /api/settings/update-check': { enabled: true },
    })
    const w = mountC(SettingsView)
    await flushPromises()
    const box = w.find('section[aria-labelledby=update-h] input[type=checkbox]')
    expect((box.element as HTMLInputElement).checked).toBe(false)
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await box.setValue(true)
    await w.find('section[aria-labelledby=update-h] form').trigger('submit')
    await flushPromises()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(put.body!)).toEqual({ enabled: true })
  })
})
