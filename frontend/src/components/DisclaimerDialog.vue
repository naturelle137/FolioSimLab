<script setup lang="ts">
import { nextTick, onMounted, ref } from 'vue'
import BrandLogo from '@/components/BrandLogo.vue'
import { useDialog } from '@/a11y'
import { apiGet, apiSend } from '@/api/client'

// null = still loading, false = must be accepted, true = accepted (stored server-side).
const emit = defineEmits<{ accepted: [] }>()
const accepted = ref<boolean | null>(null)
const failed = ref(false)
const button = ref<HTMLButtonElement | null>(null)
const dialog = ref<HTMLElement | null>(null)
useDialog(() => accepted.value === false, dialog) // no Escape: the notice must be accepted

onMounted(async () => {
  try {
    accepted.value = (await apiGet<{ accepted: boolean }>('/settings/disclaimer')).accepted
  } catch {
    accepted.value = false // fail closed: the dialog is shown until acceptance is stored
  }
  if (accepted.value) emit('accepted')
  await nextTick() // the dialog is rendered only now
  button.value?.focus()
})

async function accept() {
  failed.value = false
  try {
    accepted.value = (await apiSend<{ accepted: boolean }>('PUT', '/settings/disclaimer')).accepted
    if (accepted.value) emit('accepted')
  } catch {
    failed.value = true
  }
}
</script>

<template>
  <div
    v-if="accepted === false"
    class="backdrop"
  >
    <div
      ref="dialog"
      class="dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="disclaimer-title"
    >
      <BrandLogo />
      <h2 id="disclaimer-title">
        {{ $t('disclaimer.title') }}
      </h2>
      <ul>
        <li>{{ $t('disclaimer.noAdvice') }}</li>
        <li>{{ $t('disclaimer.noOrders') }}</li>
        <li>{{ $t('disclaimer.thirdPartyData') }}</li>
      </ul>
      <p
        v-if="failed"
        class="error"
        role="alert"
      >
        {{ $t('disclaimer.saveFailed') }}
      </p>
      <button
        ref="button"
        type="button"
        class="primary"
        @click="accept"
      >
        {{ $t('disclaimer.accept') }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.backdrop {
  position: fixed;
  inset: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-4);
  background: color-mix(in srgb, var(--color-nav-bg) 70%, transparent);
}
.dialog {
  box-sizing: border-box;
  max-width: 36rem;
  max-height: 100%;
  overflow: auto;
  padding: var(--space-6);
  background: var(--color-surface);
  border-radius: var(--radius-lg);
  box-shadow: var(--elevation-2);
}
h2 {
  margin: 0 0 var(--space-3);
  font-size: var(--font-size-lg);
}
ul {
  margin: 0 0 var(--space-4);
  padding-left: var(--space-6);
}
li + li {
  margin-top: var(--space-2);
}
.error {
  color: var(--color-negative);
}
</style>
