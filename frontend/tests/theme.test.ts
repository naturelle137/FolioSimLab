import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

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

  it('light text/background pairs meet WCAG AA (4.5:1)', () => {
    const k = tokens('light')
    const pairs: [string, string][] = [
      ['--color-text', '--color-bg'],
      ['--color-text', '--color-surface'],
      ['--color-text', '--color-surface-alt'],
      ['--color-text-muted', '--color-bg'],
      ['--color-text-muted', '--color-surface'],
      ['--color-nav-text', '--color-nav-bg'],
      ['--color-on-primary', '--color-primary'],
      ['--color-primary-text', '--color-surface'],
      ['--color-negative', '--color-surface'],
      ['--color-warning', '--color-surface'],
    ]
    for (const [fg, bg] of pairs) {
      const ratio = contrast(k[fg], k[bg])
      expect(ratio, `${fg} on ${bg}: ${ratio.toFixed(2)}`).toBeGreaterThanOrEqual(4.5)
    }
  })
})
