import { mount } from '@vue/test-utils'
import { createMemoryHistory } from 'vue-router'
import { describe, expect, it } from 'vitest'
import App from '@/App.vue'
import de from '@/locales/de.json'
import { createAppI18n } from '@/i18n'
import { createAppRouter } from '@/router'
import { apiUrl } from '@/api/client'
import { applyTheme } from '@/theme'

async function mountApp(path = '/') {
  const router = createAppRouter(createMemoryHistory())
  router.push(path)
  await router.isReady()
  return mount(App, { global: { plugins: [createAppI18n(), router] } })
}

describe('app shell', () => {
  it('shows "page not found" with a link home for unknown addresses only', async () => {
    const w = await mountApp('/gibt/es/nicht')
    expect(w.find('main h1').text()).toBe(de.views.notFound.title)
    expect(w.find('main a[href="/"]').text()).toBe(de.views.notFound.home)
    const router = createAppRouter(createMemoryHistory())
    for (const path of ['/', '/depots', '/depots/x', '/daten', '/forschung', '/wissen', '/vergleich', '/einstellungen']) {
      expect(router.resolve(path).name, path).not.toBe('not-found')
    }
  })

  it('renders header, German navigation, view and disclaimer', async () => {
    const w = await mountApp()
    expect(w.find('header img').attributes('alt')).toBe(de.app.logoAlt)
    const links = w.findAll('nav a').map((a) => a.text())
    expect(links).toEqual([de.nav.overview, de.nav.portfolios, de.nav.data, de.nav.comparison, de.nav.settings])
    expect(w.find('footer').text()).toBe('Keine Anlageberatung')
    expect(w.find('main h1').text()).toBe(de.views.overview.title)
  })

  it('lists the Labor entry (research, knowledge) only once enabled or used', async () => {
    const { lab, setLabEnabled } = await import('@/lab')
    const w = await mountApp()
    expect(w.findAll('nav a').map((a) => a.text())).not.toContain(de.nav.lab)
    setLabEnabled(true)
    await w.vm.$nextTick()
    expect(w.findAll('nav a').map((a) => a.text())).toEqual([de.nav.overview, de.nav.portfolios, de.nav.data, de.nav.lab, de.nav.comparison, de.nav.settings])
    setLabEnabled(false)
    lab.used = true
    await w.vm.$nextTick()
    expect(w.findAll('nav a').map((a) => a.text())).toContain(de.nav.lab)
    lab.used = false
  })

  it.each([
    ['/depots', de.views.portfolios.title],
    ['/daten', de.views.data.title],
    ['/forschung', de.views.research.title],
    ['/vergleich', de.views.comparison.title],
    ['/einstellungen', de.views.settings.title],
  ])('routes %s to its placeholder', async (path, title) => {
    const w = await mountApp(path)
    expect(w.find('main h1').text()).toBe(title)
  })
})

describe('api client / theme', () => {
  it('builds URLs from the serving origin', () => {
    expect(apiUrl('/health', 'http://127.0.0.1:8765')).toBe('http://127.0.0.1:8765/api/health')
  })
  it('sets data-theme on the root element', () => {
    const el = document.createElement('html')
    applyTheme('dark', el)
    expect(el.getAttribute('data-theme')).toBe('dark')
  })
})
