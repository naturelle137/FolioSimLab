// @vitest-environment node
import { ESLint } from 'eslint'
import { describe, expect, it } from 'vitest'

async function restricted(code: string) {
  const [result] = await new ESLint().lintText(code, { filePath: 'e2e/example.spec.ts' })
  return result!.messages.filter((m) => m.ruleId === 'no-restricted-syntax').length
}

const wrap = (body: string) => `export async function f(page: any, shotPath: any, w: number) { ${body} }\n`

describe('E2E screenshot lint rule', () => {
  it.each([
    "await page.screenshot({ path: '../docs/pr-artifacts/x/a.png' })",
    'await page.screenshot({ path: `../docs/screenshots/a-${w}.png` })',
    "const dir = '../docs/screenshots'; return dir",
    "return ['..', 'docs', 'a.png']",
    "await page.screenshot({ path: 'a.png' })",
    'const path = `a-${w}.png`; await page.screenshot({ path })',
    "await page.screenshot({ ...(w ? { path: 'a.png' } : {}) })",
  ])('rejects %s', async (body) => {
    expect(await restricted(wrap(body))).toBeGreaterThan(0)
  })

  it('accepts the shared helper', async () => {
    expect(await restricted(wrap('await page.screenshot({ path: shotPath(`a-${w}.png`), fullPage: true })'))).toBe(0)
  }, 30_000)
})
