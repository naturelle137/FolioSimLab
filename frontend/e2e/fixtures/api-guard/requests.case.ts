import type { Page } from '@playwright/test'
import { expect, test } from '../../test'

const send = (page: Page, path: string, method = 'GET') =>
  page.evaluate(async ([path, method]) => (await fetch(path!, { method })).status, [path, method])

test('unanswered POST', async ({ page }) => {
  await page.route('**/api/settings/**', (route) => route.fulfill({ json: {} }))
  await page.goto('/favicon.svg')
  await send(page, '/api/portfolios?x=1', 'POST')
})

test('passed on with fallback', async ({ page }) => {
  await page.route('**/api/**', (route) => route.fallback())
  await page.goto('/favicon.svg')
  await send(page, '/api/update', 'PUT')
})

test('own page of the browser', async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL })
  await page.goto('/favicon.svg')
  await send(page, '/api/settings/theme', 'DELETE')
  await page.close()
})

test('own browser', async ({ playwright, baseURL }) => {
  const browser = await playwright.chromium.launch()
  const page = await browser.newPage({ baseURL })
  await page.goto('/favicon.svg')
  await send(page, '/api/data/update', 'POST')
  await browser.close()
})

test('answered', async ({ page }) => {
  await page.route('**/api/**', (route) => route.fulfill({ json: {} }))
  await page.goto('/favicon.svg')
  expect(await send(page, '/api/update', 'POST')).toBe(200)
})
