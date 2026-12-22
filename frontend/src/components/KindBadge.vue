<script setup lang="ts">
/** Type of a portfolio: real depot or simulation (#359). */
defineProps<{ kind: 'real' | 'simulation' }>()
</script>

<template>
  <span
    class="kind-badge"
    :data-kind="kind"
    data-testid="kind-badge"
  >{{ $t(`portfolio.kind.${kind}`) }}</span>
</template>

<style scoped>
.kind-badge { display: inline-block; font-size: var(--font-size-sm, 0.875rem); font-weight: var(--font-weight-bold); color: var(--color-text); background: var(--color-surface-alt); border: 1px solid var(--color-border); border-radius: var(--radius-lg); padding: 0 var(--space-3); vertical-align: middle; }
.kind-badge[data-kind='real'] { border-color: var(--color-positive); }
</style>
