<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiError, apiGet, apiSend } from '@/api/client'
import { ACTIVE_PHASES, waitForRestart, type UpdateStatus } from '@/updateStatus'

interface Notice { version: string; url: string; notes: string; installable: boolean; manual_reason: string | null }

const notice = ref<Notice | null>(null)
const status = ref<UpdateStatus | null>(null)
const lastResult = ref<UpdateStatus['last']>(null)
const busy = ref(false)
const reconnectFailed = ref(false)
const startError = ref<string | null>(null)
let timer: ReturnType<typeof setTimeout> | undefined
let gone = false

const active = computed(() => !!status.value && ACTIVE_PHASES.includes(status.value.phase))
const failure = computed(() => (status.value?.phase === 'failed' ? status.value.error : null))
// a result worth telling once: a finished update, a rollback, or a failure after a restart
const last = computed(() => {
  const l = status.value ? status.value.last : lastResult.value
  if (!l || failure.value) return null
  return l.ok && !['updated', 'rolled_back'].includes(l.key) ? null : l
})

async function refresh() {
  try {
    status.value = await apiGet<UpdateStatus>('/update/status')
  } catch {
    return // the server may be restarting
  }
  if (status.value.phase === 'restarting') {
    void reconnect(status.value.running)
  } else if (active.value && !gone) {
    timer = setTimeout(refresh, 1000)
  }
}

async function reconnect(running: string) {
  reconnectFailed.value = false
  const outcome = await waitForRestart(running)
  if (gone) return
  if (outcome === 'timeout') reconnectFailed.value = true
  else window.location.reload() // the new (or restored) version serves a fresh page
}

onMounted(async () => {
  try {
    const u = await apiGet<{ notice: Notice | null; last: UpdateStatus['last'] }>('/update')
    notice.value = u.notice
    lastResult.value = u.last
  } catch {
    notice.value = null // optional feature: stay silent
  }
  // an update may be running or have failed while this page was loading
  if (notice.value) await refresh()
})
onBeforeUnmount(() => {
  gone = true
  clearTimeout(timer)
})

async function install() {
  startError.value = null
  busy.value = true
  try {
    status.value = await apiSend<UpdateStatus>('POST', '/update/install')
    timer = setTimeout(refresh, 500)
  } catch (e) {
    startError.value = e instanceof ApiError ? e.message : 'update.error.unexpected'
  } finally {
    busy.value = false
  }
}

async function dismiss() {
  notice.value = null
  try {
    await apiSend('POST', '/update/dismiss')
  } catch {
    /* the notice is gone for this session; it may reappear next start */
  }
}

async function acknowledge() {
  try {
    status.value = await apiSend<UpdateStatus>('POST', '/update/acknowledge')
  } catch {
    if (status.value) status.value = { ...status.value, last: null, phase: 'idle', error: null }
  }
  lastResult.value = null
}
</script>

<template>
  <aside
    v-if="notice || last || failure"
    class="update-notice"
    role="status"
    data-testid="update-notice"
  >
    <div class="body">
      <template v-if="notice">
        <strong>{{ $t('update.notice', { version: notice.version }) }}</strong>
        <template v-if="notice.notes">
          <span class="muted">{{ $t('update.notesTitle') }}</span>
          <pre class="notes">{{ notice.notes }}</pre>
        </template>
        <p
          v-if="active"
          data-testid="update-progress"
        >
          {{ $t(`update.phase.${status!.phase}`) }}
        </p>
        <p
          v-if="reconnectFailed"
          class="error"
        >
          {{ $t('update.reconnectFailed') }}
        </p>
        <p
          v-if="failure || startError"
          class="error"
          data-testid="update-error"
        >
          {{ $t(failure ? `update.error.${failure.key}` : startError!) }}
          <span
            v-if="failure?.detail"
            class="muted"
          >{{ failure.detail }}</span>
          {{ $t('update.oldVersionRuns') }}
        </p>
        <p
          v-if="!notice.installable"
          class="muted"
        >
          {{ $t(`update.manual.${notice.manual_reason ?? 'platform'}`) }}
        </p>
        <div class="actions">
          <button
            v-if="notice.installable"
            type="button"
            class="primary"
            :disabled="busy || active"
            @click="install"
          >
            {{ $t('update.install') }}
          </button>
          <a
            :href="notice.url"
            rel="noreferrer noopener"
            target="_blank"
          >{{ $t('update.link') }}</a>
        </div>
      </template>
      <p
        v-if="last"
        :class="last.ok ? 'ok' : 'error'"
        data-testid="update-last"
      >
        {{ $t($te(`update.last.${last.key}`) ? `update.last.${last.key}` : 'update.last.other', { version: last.version }) }}
      </p>
      <p
        v-if="failure && !notice"
        class="error"
      >
        {{ $t(`update.error.${failure.key}`) }} {{ $t('update.oldVersionRuns') }}
      </p>
    </div>
    <button
      v-if="notice && !active"
      type="button"
      @click="dismiss"
    >
      {{ $t('update.dismiss') }}
    </button>
    <button
      v-else-if="last || failure"
      type="button"
      @click="acknowledge"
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
.body p {
  margin: 0;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-4);
}
.actions a {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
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
