import { spawnSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { stripVTControlCharacters } from 'node:util'
import type { JSONReport, JSONReportSuite } from '@playwright/test/reporter'
import { expect, test } from './test'

const cli = createRequire(import.meta.url).resolve('@playwright/test/cli')

const specs = (suite: JSONReportSuite): JSONReportSuite['specs'] => [...suite.specs, ...(suite.suites ?? []).flatMap(specs)]

test('an unanswered /api request fails the test with method and path', () => {
  const info = test.info()
  test.setTimeout(120_000)
  const run = spawnSync(
    process.execPath,
    [cli, 'test', '-c', 'e2e/fixtures/api-guard/playwright.config.ts', '--reporter=json', `--output=${info.outputPath('cases')}`],
    { encoding: 'utf8' },
  )
  const results = Object.fromEntries(
    (JSON.parse(run.stdout) as JSONReport).suites.flatMap(specs).map((spec) => {
      const result = spec.tests[0]!.results[0]!
      return [spec.title, [result.status, stripVTControlCharacters(result.errors.map((e) => e.message).join('\n'))]]
    }),
  )
  for (const [title, request] of [
    ['unanswered POST', 'POST /api/portfolios'],
    ['passed on with fallback', 'PUT /api/update'],
    ['own page of the browser', 'DELETE /api/settings/theme'],
    ['own browser', 'POST /api/data/update'],
  ] as const) {
    expect(results[title], title).toEqual(['failed', expect.stringContaining(request)])
  }
  expect(results['answered']).toEqual(['passed', ''])
})
