import { createRouter, createWebHistory, type RouterHistory } from 'vue-router'
import PortfolioView from '@/views/PortfolioView.vue'
import DataView from '@/views/DataView.vue'
import PortfoliosView from '@/views/PortfoliosView.vue'
import ResearchView from '@/views/ResearchView.vue'
import ComparisonView from '@/views/ComparisonView.vue'
import KnowledgeView from '@/views/KnowledgeView.vue'
import SettingsView from '@/views/SettingsView.vue'
import NotFoundView from '@/views/NotFoundView.vue'

const VIEWS = { overview: PortfolioView, portfolios: PortfoliosView, data: DataView, research: ResearchView, knowledge: KnowledgeView, comparison: ComparisonView, settings: SettingsView } as const

export const NAV_ITEMS = [
  { section: 'overview', path: '/' },
  { section: 'portfolios', path: '/depots' },
  { section: 'data', path: '/daten' },
  { section: 'research', path: '/forschung' },
  { section: 'knowledge', path: '/wissen' },
  { section: 'comparison', path: '/vergleich' },
  { section: 'settings', path: '/einstellungen' },
] as const

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  return createRouter({
    history,
    routes: [{ path: '/depots/:id', name: 'portfolio-detail', component: PortfolioView }, ...NAV_ITEMS.map(({ section, path }) => ({
      path,
      name: section,
      component: VIEWS[section],
      props: section === 'overview' || section === 'portfolios' ? { section } : {},
    })), { path: '/:pathMatch(.*)*', name: 'not-found', component: NotFoundView }],
  })
}
