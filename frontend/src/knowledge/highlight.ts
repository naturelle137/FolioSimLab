/** Pure helpers for showing evidence: split section text around fact spans and search snippets. */
export interface Span {
  start: number
  end: number
  id: string
}
export interface Segment {
  text: string
  /** ids of the facts whose quote covers this segment (empty: plain text) */
  ids: string[]
}

/**
 * Split `text` (which begins at document offset `sectionStart`) into segments; `spans` use document
 * offsets as stored with the facts. Spans outside the section are ignored; overlaps list all ids.
 */
export function segments(text: string, sectionStart: number, spans: Span[]): Segment[] {
  const local = spans
    .map((s) => ({ id: s.id, a: Math.max(0, s.start - sectionStart), b: Math.min(text.length, s.end - sectionStart) }))
    .filter((s) => s.b > s.a)
  const cuts = [...new Set([0, text.length, ...local.flatMap((s) => [s.a, s.b])])].sort((x, y) => x - y)
  const out: Segment[] = []
  for (let i = 0; i < cuts.length - 1; i++) {
    const [a, b] = [cuts[i], cuts[i + 1]]
    out.push({ text: text.slice(a, b), ids: local.filter((s) => s.a <= a && s.b >= b).map((s) => s.id) })
  }
  return out
}

/** FTS5 snippets mark hits as `[hit]`; returns alternating plain and marked parts. */
export function snippetParts(snippet: string): { text: string; hit: boolean }[] {
  return snippet
    .split(/(\[[^\]]*\])/)
    .filter((p) => p !== '')
    .map((p) => (p.startsWith('[') && p.endsWith(']') ? { text: p.slice(1, -1), hit: true } : { text: p, hit: false }))
}
