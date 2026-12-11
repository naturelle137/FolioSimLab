import { createRouter, createWebHistory, type RouterHistory } from 'vue-router'
import PlaceholderView from '@/views/PlaceholderView.vue'

export const NAV_ITEMS = [
  { section: 'overview', path: '/' },
  { section: 'portfolios', path: '/depots' },
  { section: 'data', path: '/daten' },
  { section: 'settings', path: '/einstellungen' },
] as const

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  return createRouter({
    history,
    routes: NAV_ITEMS.map(({ section, path }) => ({
      path,
      name: section,
      component: PlaceholderView,
      props: { section },
    })),
  })
}
