<script setup lang="ts">
import UpdateNotice from '@/components/UpdateNotice.vue'
import DisclaimerDialog from '@/components/DisclaimerDialog.vue'
import OnboardingFlow from '@/components/OnboardingFlow.vue'
import { loadOnboarding } from '@/onboarding'
import { NAV_ITEMS } from '@/router'
import { LAB_SECTIONS, labVisible, markLabUsed } from '@/lab'
import { computed, watch } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const isLab = (section: string) => (LAB_SECTIONS as readonly string[]).includes(section)
/** Research and knowledge share one "Labor" entry, shown once enabled or used. */
interface NavLink { key: string; label: string; path: string; active: boolean }
const links = computed(() => NAV_ITEMS.flatMap((item): NavLink[] => {
  if (!isLab(item.section)) return [{ key: item.section, label: `nav.${item.section}`, path: item.path, active: false }]
  if (item.section !== LAB_SECTIONS[0] || !labVisible.value) return []
  return [{ key: 'lab', label: 'nav.lab', path: item.path, active: LAB_SECTIONS.some((s) => route.name === s) }]
}))
watch(() => route.name, (name) => { if (LAB_SECTIONS.some((s) => s === name)) markLabUsed() }, { immediate: true })

function focusMain() {
  document.getElementById('main')?.focus()
}
</script>

<template>
  <div class="shell">
    <a
      class="skip-link"
      href="#main"
      @click.prevent="focusMain"
    >{{ $t('app.skipToContent') }}</a>
    <DisclaimerDialog @accepted="loadOnboarding" />
    <OnboardingFlow />
    <header class="shell-header">
      <img
        class="logo"
        src="/logo.svg"
        :alt="$t('app.logoAlt')"
        width="32"
        height="32"
      >
      <span class="app-name">{{ $t('app.name') }}</span>
    </header>
    <nav
      class="shell-nav"
      :aria-label="$t('nav.label')"
    >
      <RouterLink
        v-for="item in links"
        :key="item.key"
        :to="item.path"
        :class="{ 'router-link-exact-active': item.active }"
        :aria-current="item.active ? 'page' : undefined"
      >
        {{ $t(item.label) }}
      </RouterLink>
    </nav>
    <main
      id="main"
      class="shell-main"
      tabindex="-1"
    >
      <UpdateNotice />
      <RouterView />
    </main>
    <footer class="shell-footer">
      {{ $t('footer.disclaimer') }}
    </footer>
  </div>
</template>

<style>
html,
body {
  margin: 0;
  background: var(--color-bg);
  color: var(--color-text);
  font-family: var(--font-family);
  font-size: var(--font-size-md);
  line-height: var(--line-height);
}
</style>

<style scoped>
.shell {
  display: grid;
  grid-template: 'header header' auto 'nav main' 1fr 'footer footer' auto / 14rem 1fr;
  min-height: 100vh;
}
.shell-header {
  grid-area: header;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-6);
  background: var(--color-nav-bg);
  color: var(--color-nav-text);
  box-shadow: var(--elevation-2);
}
.app-name {
  font-size: var(--font-size-lg);
  font-weight: var(--font-weight-bold);
}
.shell-nav {
  grid-area: nav;
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  padding: var(--space-4);
  background: var(--color-surface);
  border-right: 1px solid var(--color-border);
}
.shell-nav a {
  padding: var(--space-2) var(--space-3);
  min-height: 1.5rem;
  border-radius: var(--radius-sm);
  color: var(--color-text);
  text-decoration: none;
}
.shell-nav a:hover {
  background: var(--color-surface-alt);
}
.shell-nav a.router-link-exact-active {
  background: var(--color-nav-bg);
  color: var(--color-nav-text);
  font-weight: var(--font-weight-bold);
}
/* Visible only on keyboard focus (WCAG 2.4.1 bypass blocks). */
.skip-link {
  position: absolute;
  left: var(--space-2);
  top: -4rem;
  z-index: 20;
  padding: var(--space-2) var(--space-3);
  background: var(--color-surface);
  color: var(--color-text);
  border: 2px solid var(--color-focus);
  border-radius: var(--radius-sm);
}
.skip-link:focus {
  top: var(--space-2);
}
.shell-main:focus {
  outline: none;
}
a:focus-visible {
  outline: 2px solid var(--color-focus);
  outline-offset: 2px;
}
.shell-nav a:focus-visible {
  outline-color: var(--color-nav-text);
}
.shell-main {
  grid-area: main;
  padding: var(--space-6);
  min-width: 0;
}
.shell-footer {
  grid-area: footer;
  padding: var(--space-3) var(--space-6);
  border-top: 1px solid var(--color-border);
  background: var(--color-surface);
  color: var(--color-text-muted);
  font-size: var(--font-size-sm);
}
@media (max-width: 640px) {
  .shell {
    grid-template: 'header' auto 'nav' auto 'main' 1fr 'footer' auto / 1fr;
  }
  .shell-nav {
    flex-direction: row;
    flex-wrap: wrap;
    border-right: 0;
    border-bottom: 1px solid var(--color-border);
  }
  .shell-main {
    padding: var(--space-4);
  }
}
</style>
