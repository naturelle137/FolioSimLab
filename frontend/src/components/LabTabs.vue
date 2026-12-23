<script setup lang="ts">
import { LAB_SECTIONS } from '@/lab'
import { NAV_ITEMS } from '@/router'

const tabs = NAV_ITEMS.filter((i) => (LAB_SECTIONS as readonly string[]).includes(i.section))
</script>

<template>
  <div
    role="group"
    class="lab-tabs"
    :aria-label="$t('lab.tabs')"
    data-testid="lab-tabs"
  >
    <RouterLink
      v-for="tab in tabs"
      :key="tab.section"
      :to="tab.path"
    >
      {{ $t(`nav.${tab.section}`) }}
    </RouterLink>
  </div>
</template>

<style scoped>
.lab-tabs {
  display: flex;
  gap: var(--space-2);
  margin-bottom: var(--space-4);
}
.lab-tabs a {
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-sm);
  border: 1px solid var(--color-border);
  color: var(--color-text);
  text-decoration: none;
}
.lab-tabs a.router-link-exact-active {
  background: var(--color-nav-bg);
  color: var(--color-nav-text);
  font-weight: var(--font-weight-bold);
}
</style>
