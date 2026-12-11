import { createRouter, createWebHistory, type RouterHistory } from 'vue-router'
import DataView from '@/views/DataView.vue'
import PlaceholderView from '@/views/PlaceholderView.vue'
import SettingsView from '@/views/SettingsView.vue'

const VIEWS = { data: DataView, settings: SettingsView } as const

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
      component: VIEWS[section as keyof typeof VIEWS] ?? PlaceholderView,
      props: section in VIEWS ? {} : { section },
    })),
  })
}
