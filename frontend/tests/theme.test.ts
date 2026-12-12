import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { chartBase, resolveTheme, setThemeSetting, activeTheme } from '@/theme'

const THEMES = ['light', 'dark', 'hc-light', 'hc-dark']
const css = (t: string) => readFileSync(resolve(process.cwd(), 'src/theme', `${t}.css`), 'utf8')
const tokens = (t: string) => Object.fromEntries([...css(t).matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]))

function lum(hex: string): number {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

describe('theme tokens', () => {
  it('all themes define the same token names as light', () => {
    const ref = Object.keys(tokens('light')).sort()
    expect(ref.length).toBeGreaterThan(30)
    for (const t of THEMES) expect(Object.keys(tokens(t)).sort(), t).toEqual(ref)
  })

  it('every theme targets its own data-theme attribute', () => {
    for (const t of THEMES) expect(css(t)).toContain(`[data-theme='${t}']`)
  })

  const HC = ['hc-light', 'hc-dark']
  // [foreground, background, minimum ratio]: text 4.5, UI/graphics/large 3 (WCAG 2.2 AA); hc text 7 (AAA).
  const pairs = (hc: boolean): [string, string, number][] => {
    const text = hc ? 7 : 4.5
    const out: [string, string, number][] = []
    for (const bg of ['--color-bg', '--color-surface', '--color-surface-alt']) {
      out.push(['--color-text', bg, text], ['--color-text-muted', bg, text])
      for (const fg of ['--color-primary-text', '--color-positive', '--color-negative', '--color-warning']) out.push([fg, bg, text])
      out.push(['--color-focus', bg, 3])
      for (let n = 1; n <= 6; n++) out.push([`--chart-${n}`, bg, 3])
    }
    out.push(['--color-nav-text', '--color-nav-bg', text], ['--color-on-primary', '--color-primary', text])
    out.push(['--color-on-primary', '--color-accent', 3])
    if (hc) out.push(['--color-border', '--color-surface', 3])
    return out
  }

  it.each(THEMES)('%s token pairs meet WCAG 2.2 contrast', (t) => {
    const k = tokens(t)
    const fails: string[] = []
    for (const [fg, bg, min] of pairs(HC.includes(t))) {
      const r = contrast(k[fg], k[bg])
      if (r < min) fails.push(`${fg} on ${bg}: ${r.toFixed(2)} < ${min}`)
    }
    expect(fails).toEqual([])
  })

  it('the checker rejects a non-compliant pair', () => {
    const k = tokens('dark')
    expect(contrast('#2a3350', k['--color-bg'])).toBeLessThan(4.5)
    expect(contrast(k['--color-text-muted'], k['--color-bg'])).toBeGreaterThanOrEqual(4.5)
  })
})

describe('theme selection', () => {
  it.each([
    ['system', false, false, 'light'],
    ['system', true, false, 'dark'],
    ['system', false, true, 'hc-light'],
    ['system', true, true, 'hc-dark'],
    ['light', true, true, 'light'],
    ['hc-dark', false, false, 'hc-dark'],
  ] as const)('%s (dark=%s, more=%s) -> %s', (setting, dark, more, expected) => {
    expect(resolveTheme(setting, dark, more)).toBe(expected)
  })

  it('applies and persists the setting, and chart options read the active tokens', () => {
    setThemeSetting('hc-dark')
    expect(document.documentElement.getAttribute('data-theme')).toBe('hc-dark')
    expect(activeTheme.value).toBe('hc-dark')
    expect(localStorage.getItem('foliosimlab.theme')).toBe('hc-dark')
    document.documentElement.style.setProperty('--color-text', '#123456')
    expect((chartBase().textStyle as { color: string }).color).toBe('#123456')
    document.documentElement.style.removeProperty('--color-text')
  })
})
