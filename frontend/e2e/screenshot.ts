import { basename, resolve } from 'node:path'
import { test } from '@playwright/test'

/**
 * Where a spec writes the screenshot `name` (may contain `/`).
 *
 * Default: the running test's folder below `test-results/` (ignored by git). With
 * `E2E_SCREENSHOT_DIR` set (absolute, or relative to `frontend/`): `<dir>/<group>/<name>`,
 * where `group` defaults to the spec name.
 */
export function shotPath(name: string, group = basename(test.info().file, '.spec.ts')): string {
  const dir = process.env.E2E_SCREENSHOT_DIR
  return dir ? resolve(dir, group, name) : test.info().outputPath(group, name)
}
