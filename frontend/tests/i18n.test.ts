import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SettingsView from '@/views/SettingsView.vue'
import { createAppI18n, initLanguage } from '@/i18n'
import { useFormat } from '@/i18n/format'
import de from '@/locales/de.json'
import en from '@/locales/en.json'

type Tree = { [k: string]: string | Tree }
const keys = (tree: Tree, prefix = ''): string[] =>
  Object.entries(tree).flatMap(([k, v]) => (typeof v === 'string' ? [`${prefix}${k}`] : keys(v, `${prefix}${k}.`)))
const leaf = (tree: Tree, path: string) => path.split('.').reduce<string | Tree>((n, k) => (n as Tree)[k], tree) as string
const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
afterEach(() => vi.unstubAllGlobals())

describe('catalogue parity', () => {
  it('en has exactly the keys of de', () => {
    const d = keys(de), e = keys(en)
    expect(d.filter((k) => !e.includes(k)), 'missing in en').toEqual([])
    expect(e.filter((k) => !d.includes(k)), 'missing in de').toEqual([])
  })
  it('every message uses the same placeholders in both languages and is not empty', () => {
    for (const k of keys(de)) {
      const g = leaf(de, k), l = leaf(en, k)
      expect(l.trim().length > 0 || g.trim().length === 0, `${k} empty in en`).toBe(true)
      expect(placeholders(l), k).toEqual(placeholders(g))
    }
  })
  it('detects a missing key (the check itself can fail)', () => {
    const broken = JSON.parse(JSON.stringify(en)) as Tree
    delete (broken.nav as Tree).settings
    expect(keys(de).filter((k) => !keys(broken).includes(k))).toEqual(['nav.settings'])
  })
  it('renders without missing-key warnings in both languages', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    for (const lang of ['de', 'en'] as const) {
      const i18n = createAppI18n(lang)
      for (const k of keys(de)) i18n.global.t(k, { n: 1, count: 1, p: 5, from: 'a', to: 'b' })
    }
    expect(warn).not.toHaveBeenCalled()
    warn.mockRestore()
  })
})

describe('formatting follows the active language', () => {
  it('formats numbers, percentages and dates per locale', () => {
    const out = (lang: 'de' | 'en') => {
      const i18n = createAppI18n(lang)
      let f!: ReturnType<typeof useFormat>
      mount({ setup() { f = useFormat(); return () => null } }, { global: { plugins: [i18n] } })
      return [f.number('1234.5', { style: 'currency', currency: 'EUR' }), f.percent('0.2813', { minimumFractionDigits: 2 }), f.day('2026-12-10'), f.fixed('-0.5')]
    }
    expect(out('de').map((s) => s.replace(/\s/g, ' '))).toEqual(['1.234,50 €', '28,13 %', '10.12.2026', '-0,50'])
    expect(out('en').map((s) => s.replace(/\s/g, ' '))).toEqual(['€1,234.50', '28.13%', '10/12/2026', '-0.50'])
  })
})

describe('language setting', () => {
  it('initLanguage applies the stored language and survives a failing API', async () => {
    vi.stubGlobal('fetch', async () => ({ ok: true, status: 200, statusText: 'ok', json: async () => ({ language: 'en' }) }))
    const i18n = createAppI18n()
    await initLanguage(i18n)
    expect(i18n.global.locale.value).toBe('en')
    expect(document.documentElement.lang).toBe('en')
    vi.stubGlobal('fetch', async () => { throw new Error('down') })
    const other = createAppI18n()
    await initLanguage(other)
    expect(other.global.locale.value).toBe('de')
  })

  it('the settings select PUTs the choice and switches the UI at once', async () => {
    const calls: { method: string; path: string; body?: string }[] = []
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      calls.push({ method: init?.method ?? 'GET', path: new URL(url).pathname, body: init?.body as string | undefined })
      // One body for every request; the settings page also reads the tax share from it.
      return { ok: true, status: 200, statusText: 'ok', json: async () => ({ language: 'en', freistellungsauftrag_share: '1' }) }
    })
    const i18n = createAppI18n()
    const w = mount(SettingsView, { global: { plugins: [i18n] } })
    await flushPromises()
    expect(w.find('h1').text()).toBe(de.views.settings.title)
    await w.get('[data-testid=language-select]').setValue('en')
    await flushPromises()
    expect(calls).toContainEqual({ method: 'PUT', path: '/api/settings/language', body: JSON.stringify({ language: 'en' }) })
    expect(w.find('h1').text()).toBe(en.views.settings.title)
  })

  it('keeps the UI language when saving fails', async () => {
    vi.stubGlobal('fetch', async (_u: string, init?: RequestInit) =>
      init?.method === 'PUT' ? { ok: false, status: 500, statusText: 'x', json: async () => ({}) } : { ok: false, status: 404, statusText: 'nf', json: async () => ({}) })
    const i18n = createAppI18n()
    const w = mount(SettingsView, { global: { plugins: [i18n] } })
    await flushPromises()
    await w.get('[data-testid=language-select]').setValue('en')
    await flushPromises()
    expect(i18n.global.locale.value).toBe('de')
    expect(w.get('[role=status]').text()).toBe(de.settings.saveFailed)
  })
})
