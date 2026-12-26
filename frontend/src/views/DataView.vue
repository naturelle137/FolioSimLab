<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiSend } from '@/api/client'
import InstrumentPanel from '@/components/InstrumentPanel.vue'
import OnboardingHint from '@/components/OnboardingHint.vue'

interface Gap { after: string; before: string; days: number }
interface Err { provider: string; occurred_at: string; message_key: string; detail: string }
interface Instrument {
  instrument_id: string; name: string; state: string; first_bar: string | null; last_bar: string | null
  bar_count: number; staleness_days: number | null; gaps: Gap[]; errors: Err[]; user_added?: boolean; manual?: boolean; derived?: boolean; derived_days?: number
}
interface Fx { base: string; quote: string; last_day: string | null; staleness_days: number | null; state: string }
interface Message { status: string; message_key?: string; delivered_at?: string; replaced?: boolean }
interface Run { id: number; trigger: string; status: string; started_at: string; attempt: number; retry_pending: boolean; message: Message | null }
interface Status { as_of: string; instruments: Instrument[]; fx: Fx[]; fx_attribution: string; runs?: Run[] }
interface Update { state: string; total: number; done: number; current: string | null; errors: { subject: string; message_key: string; detail: string }[] }

const { t, te, locale } = useI18n()
const status = ref<Status | null>(null)
const update = ref<Update>({ state: 'idle', total: 0, done: 0, current: null, errors: [] })
const failed = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined

const running = computed(() => update.value.state === 'running')
const msg = (key: string, detail: string) => (te(`errors.${key}`) ? t(`errors.${key}`) : detail)
const stateLabel = (s: string) => (te(`data.state.${s}`) ? t(`data.state.${s}`) : s)
// Run times are local time without offset.
const when = (v: string) =>
  new Intl.DateTimeFormat(locale.value === 'en' ? 'en-GB' : 'de-DE', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(v))
const triggerLabel = (r: Run) => t(`data.runs.trigger.${r.trigger}`, { n: r.attempt })
function messageLabel(m: Message | null) {
  if (!m) return '–'
  if (m.delivered_at) return t('data.runs.message.late', { time: when(m.delivered_at) })
  if (m.replaced) return t('data.runs.message.replaced')
  if (m.status !== 'failed') return t(`data.runs.message.${m.status}`)
  const key = `settings.notify.error.${(m.message_key ?? '').replace('notifications.', '')}`
  return t('data.runs.message.failed', { error: te(key) ? t(key) : t('settings.notify.error.error') })
}

async function refresh() {
  try {
    status.value = await apiGet<Status>('/data/status')
    failed.value = false
  } catch {
    failed.value = true
  }
}

async function poll() {
  try {
    update.value = await apiGet<Update>('/data/update')
  } catch {
    failed.value = true
    return
  }
  if (update.value.state === 'running') {
    timer = setTimeout(poll, 500)
  } else {
    await refresh()
  }
}

async function start() {
  failed.value = false
  try {
    update.value = await apiSend<Update>('POST', '/data/update')
  } catch {
    // 409 = an update is already running: just follow it
  }
  await poll()
}

onMounted(async () => {
  await refresh()
  await poll() // pick up an update that is already running
})
onUnmounted(() => clearTimeout(timer))
</script>

<template>
  <div>
    <section class="card">
      <h1>{{ $t('views.data.title') }}</h1>
      <p class="muted">
        {{ $t('data.intro') }}
      </p>
      <button
        type="button"
        class="primary"
        :disabled="running"
        @click="start"
      >
        {{ $t('data.update') }}
      </button>
      <div
        v-if="running || update.state === 'done'"
        class="progress"
        role="status"
      >
        <progress
          :max="Math.max(update.total, 1)"
          :value="update.done"
          :aria-label="$t('data.progress')"
        />
        <span>
          {{ running ? $t('data.running', { done: update.done, total: update.total, current: update.current ?? '–' }) : $t('data.finished', { done: update.done, total: update.total }) }}
        </span>
      </div>
      <ul
        v-if="update.errors.length"
        class="error"
      >
        <li
          v-for="(e, i) in update.errors"
          :key="i"
        >
          {{ `${e.subject}: ${msg(e.message_key, e.detail)}` }}
        </li>
      </ul>
      <p
        v-if="failed"
        class="error"
        role="alert"
      >
        {{ $t('data.loadFailed') }}
      </p>
    </section>

    <section
      class="card"
      aria-labelledby="inst-h"
    >
      <h2 id="inst-h">
        {{ $t('data.instruments') }}
      </h2>
      <template v-if="status && !status.instruments.length">
        <p class="muted">
          {{ $t('data.empty') }}
        </p>
        <OnboardingHint step="data" />
      </template>
      <div
        v-else-if="status"
        class="table-wrap"
        tabindex="0"
      >
        <table>
          <thead>
            <tr>
              <th>{{ $t('data.col.instrument') }}</th>
              <th>{{ $t('data.col.state') }}</th>
              <th>{{ $t('data.col.firstBar') }}</th>
              <th>{{ $t('data.col.lastBar') }}</th>
              <th class="num">
                {{ $t('data.col.bars') }}
              </th>
              <th class="num">
                {{ $t('data.col.staleness') }}
              </th>
              <th class="num">
                {{ $t('data.col.gaps') }}
              </th>
              <th>{{ $t('data.col.errors') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="i in status.instruments"
              :key="i.instrument_id"
            >
              <td>
                {{ i.name }} <span class="muted">{{ i.instrument_id }}</span>
                <span
                  v-if="i.user_added"
                  class="tag"
                >{{ $t('instruments.own') }}</span>
                <span
                  v-if="i.manual"
                  class="tag"
                >{{ $t('instruments.manual') }}</span>
                <span
                  v-if="i.derived"
                  class="tag"
                  data-testid="derived-tag"
                  :title="$t('instruments.derivedDays', { n: i.derived_days ?? 0 })"
                >{{ $t('instruments.derived') }}</span>
              </td>
              <td :class="i.state === 'ok' ? 'ok' : i.state === 'no_data' ? 'error' : 'muted'">
                {{ stateLabel(i.state) }}
              </td>
              <td>{{ i.first_bar ?? '–' }}</td>
              <td>{{ i.last_bar ?? '–' }}</td>
              <td class="num">
                {{ i.bar_count }}
              </td>
              <td class="num">
                {{ i.staleness_days ?? '–' }}
              </td>
              <td class="num">
                {{ i.gaps.length }}
              </td>
              <td>
                <span
                  v-for="(e, n) in i.errors"
                  :key="n"
                  class="error"
                >{{ msg(e.message_key, e.detail) }}<br></span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section
      v-if="status?.runs?.length"
      class="card"
      aria-labelledby="runs-h"
    >
      <h2 id="runs-h">
        {{ $t('data.runs.title') }}
      </h2>
      <p class="muted">
        {{ $t('data.runs.intro') }}
      </p>
      <div
        class="table-wrap"
        tabindex="0"
      >
        <table class="runs">
          <thead>
            <tr>
              <th>{{ $t('data.runs.col.time') }}</th>
              <th>{{ $t('data.runs.col.trigger') }}</th>
              <th>{{ $t('data.col.state') }}</th>
              <th>{{ $t('data.runs.col.message') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="r in status.runs"
              :key="r.id"
            >
              <td>{{ when(r.started_at) }}</td>
              <td>{{ triggerLabel(r) }}</td>
              <td :class="r.status === 'ok' ? 'ok' : r.status === 'failed' ? 'error' : 'muted'">
                {{ $t(`data.runs.status.${r.status}`) }}
                <span
                  v-if="r.retry_pending && r === status.runs[0]"
                  class="muted"
                >{{ $t('data.runs.retryPending') }}</span>
              </td>
              <td>{{ messageLabel(r.message) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <InstrumentPanel @changed="refresh" />

    <section
      v-if="status && status.fx.length"
      class="card"
      aria-labelledby="fx-h"
    >
      <h2 id="fx-h">
        {{ $t('data.fx') }}
      </h2>
      <div
        class="table-wrap"
        tabindex="0"
      >
        <table>
          <thead>
            <tr>
              <th>{{ $t('data.col.pair') }}</th>
              <th>{{ $t('data.col.state') }}</th>
              <th>{{ $t('data.col.lastBar') }}</th>
              <th class="num">
                {{ $t('data.col.staleness') }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="f in status.fx"
              :key="f.quote"
            >
              <td>{{ `${f.base}/${f.quote}` }}</td>
              <td :class="f.state === 'ok' ? 'ok' : f.state === 'no_data' ? 'error' : 'muted'">
                {{ stateLabel(f.state) }}
              </td>
              <td>{{ f.last_day ?? '–' }}</td>
              <td class="num">
                {{ f.staleness_days ?? '–' }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="muted">
        {{ status.fx_attribution }}
      </p>
    </section>
  </div>
</template>

<style scoped>
.progress {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-3);
  margin-top: var(--space-3);
}
.tag {
  display: inline-block;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  padding: 0 var(--space-2);
  white-space: nowrap;
}
progress {
  accent-color: var(--color-primary);
}
/* Narrow screens: one block per run, so the message stays in view. */
@media (max-width: 600px) {
  .runs thead {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
  .runs,
  .runs tbody,
  .runs td {
    display: block;
  }
  .runs tr {
    display: flex;
    flex-wrap: wrap;
    column-gap: var(--space-3);
    padding: var(--space-2) 0;
    border-bottom: 1px solid var(--color-border);
  }
  .runs td {
    padding: 0;
    border: 0;
  }
  .runs td:last-child {
    flex-basis: 100%;
  }
}
</style>
