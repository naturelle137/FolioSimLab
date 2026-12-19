import { existsSync } from 'node:fs'
import { join, resolve, sep } from 'node:path'
import { expect, test } from '@playwright/test'
import { shotPath } from './screenshot'

const saved = process.env.E2E_SCREENSHOT_DIR
test.afterEach(() => {
  if (saved === undefined) delete process.env.E2E_SCREENSHOT_DIR
  else process.env.E2E_SCREENSHOT_DIR = saved
})

test('screenshots go to the test output folder by default', async ({ page }, info) => {
  delete process.env.E2E_SCREENSHOT_DIR
  const path = shotPath('page.png')
  expect(path.startsWith(info.outputDir + sep)).toBe(true)
  await page.screenshot({ path: shotPath('page.png') })
  expect(existsSync(path)).toBe(true)
})

test('E2E_SCREENSHOT_DIR names the target folder', async ({ page }, info) => {
  const dir = info.outputPath('target')
  process.env.E2E_SCREENSHOT_DIR = dir
  await page.screenshot({ path: shotPath('page.png') })
  expect(existsSync(join(dir, 'screenshot', 'page.png'))).toBe(true)
  expect(shotPath('en/page.png', '')).toBe(join(dir, 'en', 'page.png'))
  process.env.E2E_SCREENSHOT_DIR = 'shots'
  expect(shotPath('page.png')).toBe(resolve('shots', 'screenshot', 'page.png'))
})
