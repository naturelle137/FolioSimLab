<script setup lang="ts">
defineProps<{ section: 'overview' | 'portfolios' | 'data' | 'settings' }>()
</script>

<template>
  <section class="placeholder">
    <h1>{{ $t(`views.${section}.title`) }}</h1>
    <p>{{ $t(`views.${section}.placeholder`) }}</p>
  </section>
</template>

<style scoped>
.placeholder {
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  box-shadow: var(--elevation-1);
  padding: var(--space-6);
}
h1 {
  margin: 0 0 var(--space-3);
  font-size: var(--font-size-xl);
}
p {
  margin: 0;
  color: var(--color-text-muted);
}
</style>
