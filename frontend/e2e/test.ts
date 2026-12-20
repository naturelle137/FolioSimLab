import { expect, test as base, type Browser, type BrowserContext } from '@playwright/test'

export { expect }

const isApi = (url: URL) => url.pathname === '/api' || url.pathname.startsWith('/api/')

/**
 * `test` of all specs: a request below `/api` that no route of the test answers is stopped
 * here and fails the test with method and path.
 *
 * The guard is a context route, so page routes (also through `route.fallback()`) and later
 * context routes take precedence. It covers the contexts of the built-in `browser` and of
 * browsers a test launches with `playwright.chromium`.
 */
export const test = base.extend<{ apiGuard: void }>({
  apiGuard: [
    async ({ browser, playwright }, use) => {
      const unanswered: string[] = []
      const restore: (() => void)[] = []
      const guard = async (context: BrowserContext) => {
        await context.route(isApi, (route) => {
          const request = route.request()
          unanswered.push(`${request.method()} ${new URL(request.url()).pathname}`)
          return route.fulfill({ status: 501, json: {} })
        })
      }
      // `browser.newPage()` and the `context` fixture both go through `newContext`.
      const watch = (target: Browser) => {
        const original = target.newContext
        target.newContext = async (options) => {
          const context = await original.call(target, options)
          await guard(context)
          return context
        }
        restore.push(() => (target.newContext = original))
      }
      watch(browser)
      const launch = playwright.chromium.launch
      playwright.chromium.launch = async (options) => {
        const launched = await launch.call(playwright.chromium, options)
        watch(launched)
        return launched
      }
      restore.push(() => (playwright.chromium.launch = launch))

      await use()

      for (const undo of restore) undo()
      expect(unanswered, 'requests below /api that the test did not answer').toEqual([])
    },
    { auto: true },
  ],
})
