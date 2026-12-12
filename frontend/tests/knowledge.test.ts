import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import KnowledgeFacts, { type KFact } from '@/components/KnowledgeFacts.vue'
import KnowledgeView from '@/views/KnowledgeView.vue'
import { createAppI18n } from '@/i18n'
import { segments, snippetParts } from '@/knowledge/highlight'

const TEXT = 'Der Umsatz betrug EUR 1.234,5 Mio. im Jahr 2023.'
const QUOTE = 'EUR 1.234,5 Mio.'
const START = 100 + TEXT.indexOf(QUOTE)
const fact = (o: Partial<KFact> = {}): KFact => ({
  id: 'f1', field: 'revenue', value: '1234.5', unit: 'EUR', period: '2023', method: 'llm:qwen3:4b',
  status: 'accepted', reason_key: null, section_ordinal: 1, quote: QUOTE, ...o,
})
const mountIt = (c: object, props?: object) => mount(c, { props, global: { plugins: [createAppI18n()], stubs: { RouterLink: true } } })

describe('segments', () => {
  it('splits around the span using document offsets', () => {
    const s = segments(TEXT, 100, [{ id: 'f1', start: START, end: START + QUOTE.length }])
    expect(s.map((x) => x.text)).toEqual(['Der Umsatz betrug ', QUOTE, ' im Jahr 2023.'])
    expect(s.map((x) => x.ids)).toEqual([[], ['f1'], []])
  })
  it('ignores spans outside the section and keeps overlaps', () => {
    expect(segments('abcdef', 0, [{ id: 'x', start: 50, end: 60 }])).toEqual([{ text: 'abcdef', ids: [] }])
    const o = segments('abcdef', 0, [{ id: 'a', start: 1, end: 4 }, { id: 'b', start: 3, end: 5 }])
    expect(o.map((x) => [x.text, x.ids])).toEqual([['a', []], ['bc', ['a']], ['d', ['a', 'b']], ['e', ['b']], ['f', []]])
  })
  it('parses FTS snippets', () => {
    expect(snippetParts('…der [Umsatz] stieg')).toEqual([
      { text: '…der ', hit: false }, { text: 'Umsatz', hit: true }, { text: ' stieg', hit: false },
    ])
  })
})

describe('facts table', () => {
  it('shows status, translated reject reason and emits the selected fact', async () => {
    const rejected = fact({ id: 'f2', status: 'rejected', reason_key: 'knowledge.reject.xbrl_mismatch' })
    const w = mountIt(KnowledgeFacts, { facts: [fact(), rejected], selected: 'f2' })
    const rows = w.findAll('tbody tr')
    expect(rows[0].text()).toContain('Übernommen')
    expect(rows[1].text()).toContain('Abgelehnt')
    expect(rows[1].text()).toContain('Weicht von den XBRL-/EDGAR-Daten ab.')
    expect(rows[1].classes()).toContain('active')
    await rows[0].find('button').trigger('click')
    expect(w.emitted('select')?.[0][0]).toMatchObject({ id: 'f1' })
  })
})

type Handler = (init?: RequestInit) => unknown
function stubApi(routes: Record<string, Handler>) {
  vi.stubGlobal('fetch', async (url: string | URL, init?: RequestInit) => {
    const u = new URL(url.toString())
    const h = routes[`${init?.method ?? 'GET'} ${u.pathname}`]
    if (!h) return { ok: false, status: 404, statusText: 'nf', json: async () => ({}) }
    return { ok: true, status: 200, statusText: 'ok', json: async () => h(init) }
  })
}
afterEach(() => vi.unstubAllGlobals())

const doc = { sha256: 'a'.repeat(64), title: 'Bericht', entity_id: 'muster', available_at: '2024-03-01T00:00:00+00:00' }
const detail = {
  ...doc,
  sections: [{ ordinal: 1, heading: 'Lagebericht', text: TEXT, char_start: 100, char_end: 100 + TEXT.length }],
  facts: [
    { ...fact(), char_start: START, char_end: START + QUOTE.length },
    { ...fact({ id: 'f2', status: 'rejected', reason_key: 'knowledge.quote_mismatch', quote: 'erfunden' }), char_start: 100, char_end: 101 },
  ],
}

describe('KnowledgeView', () => {
  it('highlights the quote of the selected fact in its section', async () => {
    stubApi({
      'GET /api/knowledge/documents': () => [doc],
      'GET /api/llm/status': () => ({ status: 'ready', reason: null }),
      [`GET /api/knowledge/documents/${doc.sha256}`]: () => detail,
    })
    const w = mountIt(KnowledgeView)
    await flushPromises()
    expect(w.find('[data-testid=docs-table]').text()).toContain('aaaaaaaa')
    await w.find('[data-testid=docs-table] button').trigger('click')
    await flushPromises()
    const marks = w.findAll('mark[data-testid=quote]')
    expect(marks).toHaveLength(1) // the invented quote is not marked in the text
    expect(marks[0].text()).toBe(QUOTE)
    expect(marks[0].classes()).not.toContain('active')
    await w.findAll('[data-testid=facts-table] tbody button')[0].trigger('click')
    expect(w.find('mark.active').text()).toBe(QUOTE)
    await w.findAll('[data-testid=facts-table] tbody button')[1].trigger('click')
    expect(w.find('[data-testid=quote-unmatched]').text()).toContain('erfunden')
    expect(w.find('[data-testid=extract-blocked]').exists()).toBe(false)
  })

  it('disables extraction with the LLM status when the model is not ready', async () => {
    stubApi({
      'GET /api/knowledge/documents': () => [doc],
      'GET /api/llm/status': () => ({ status: 'not_configured', reason: 'llm.not_configured' }),
      [`GET /api/knowledge/documents/${doc.sha256}`]: () => ({ ...detail, facts: [] }),
    })
    const w = mountIt(KnowledgeView, undefined)
    await flushPromises()
    await w.find('[data-testid=docs-table] button').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid=extract]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid=extract-blocked]').text()).toContain('Nicht eingerichtet')
  })

  it('shows the empty state with the next step', async () => {
    stubApi({ 'GET /api/knowledge/documents': () => [], 'GET /api/llm/status': () => ({ status: 'ready', reason: null }) })
    const w = mountIt(KnowledgeView)
    await flushPromises()
    expect(w.text()).toContain('Noch keine Dokumente')
  })
})
