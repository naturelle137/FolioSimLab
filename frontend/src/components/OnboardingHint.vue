<script setup lang="ts">
import { computed } from 'vue'
import { onboarding, resumeOnboarding } from '@/onboarding'

// Empty-state pointer: shown only while the first-run flow is unfinished (skipped or closed).
const props = defineProps<{ step?: 'tax' | 'data' | 'portfolio' }>()
const visible = computed(() => onboarding.status !== 'done' && !onboarding.open)
const target = computed(() => props.step ?? onboarding.step)
</script>

<template>
  <div
    v-if="visible"
    class="hint"
    role="note"
    data-testid="onboarding-hint"
  >
    <span>{{ $t(`onboarding.hint.${target}`) }}</span>
    <button
      type="button"
      class="primary"
      @click="resumeOnboarding(target)"
    >
      {{ $t('onboarding.hint.action') }}
    </button>
  </div>
</template>

<style scoped>
.hint {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-3);
  margin: var(--space-3) 0;
  padding: var(--space-3) var(--space-4);
  background: var(--color-surface-alt);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}
</style>
