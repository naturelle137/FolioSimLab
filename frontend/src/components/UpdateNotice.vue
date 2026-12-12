<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { apiGet, apiSend } from '@/api/client'

interface Notice { version: string; url: string; notes: string }

const notice = ref<Notice | null>(null)

onMounted(async () => {
  try {
    notice.value = (await apiGet<{ notice: Notice | null }>('/update')).notice
  } catch {
    notice.value = null // optional feature: stay silent
  }
})

async function dismiss() {
  notice.value = null
  try {
    await apiSend('POST', '/update/dismiss')
  } catch {
    /* the notice is gone for this session; it may reappear next start */
  }
}
</script>

<template>
  <aside
    v-if="notice"
    class="update-notice"
    role="status"
    data-testid="update-notice"
  >
    <div class="body">
      <strong>{{ $t('update.notice', { version: notice.version }) }}</strong>
      <template v-if="notice.notes">
        <span class="muted">{{ $t('update.notesTitle') }}</span>
        <pre class="notes">{{ notice.notes }}</pre>
      </template>
      <a
        :href="notice.url"
        rel="noreferrer noopener"
        target="_blank"
      >{{ $t('update.link') }}</a>
    </div>
    <button
      type="button"
      @click="dismiss"
    >
      {{ $t('update.dismiss') }}
    </button>
  </aside>
</template>

<style scoped>
.update-notice {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-4);
  margin-bottom: var(--space-4);
  padding: var(--space-3) var(--space-4);
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-left: 4px solid var(--color-primary);
  border-radius: var(--radius-md);
  box-shadow: var(--elevation-1);
}
.body {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  min-width: 0;
}
.notes {
  margin: 0;
  max-height: 10rem;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: var(--font-family);
  font-size: var(--font-size-sm);
}
@media (max-width: 640px) {
  .update-notice {
    flex-direction: column;
  }
}
</style>
