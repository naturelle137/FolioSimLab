<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet } from '@/api/client'

interface Metric { value: string; level: string | null }
interface Entry {
  id: string; day: string; outcome: string; reason_key: string | null; level: string; previous_level: string
  action: string | null; metrics: Record<string, Metric>; unavailable: string[]; benchmark: string | null
}
interface Crisis { enabled: boolean; level: string; history: Entry[] }
const props = defineProps<{ portfolioId: string }>()
const { t, te } = useI18n()
const crisis = ref<Crisis | null>(null)
const shown = computed(() => !!crisis.value && (crisis.value.enabled || crisis.value.history.length > 0))
const level = (key: string) => te(`portfolio.crisis.levels.${key}`) ? t(`portfolio.crisis.levels.${key}`) : key
const percent = (v: string) => new Intl.NumberFormat('de-DE', { style: 'percent', maximumFractionDigits: 2 }).format(Number(v))
const day = (v: string) => new Intl.DateTimeFormat('de-DE', { timeZone: 'UTC', day: '2-digit', month: '2-digit', year: 'numeric' }).format(new Date(`${v}T00:00:00Z`))
const title = (e: Entry) => e.outcome === 'skipped'
  ? t('portfolio.crisis.skipped')
  : t('portfolio.crisis.change', { from: level(e.previous_level), to: level(e.level) })
async function load() {
  crisis.value = await apiGet<Crisis>(`/portfolios/${props.portfolioId}/crisis`).catch(() => null)  // optional panel: stays hidden if unavailable
}
watch(() => props.portfolioId, load, { immediate: true })
</script>

<template>
  <section
    v-if="shown"
    class="card"
    data-testid="crisis"
  >
    <h2>{{ $t('portfolio.crisis.title') }}</h2>
    <template v-if="crisis">
      <p>
        {{ $t('portfolio.crisis.current') }}
        <span
          class="badge"
          :class="`level-${crisis.level}`"
          data-testid="crisis-level"
        >{{ level(crisis.level) }}</span>
        <span v-if="!crisis.enabled"> {{ $t('portfolio.crisis.disabled') }}</span>
      </p>
      <p>{{ $t('portfolio.crisis.explain') }}</p>
      <p v-if="!crisis.history.length">
        {{ $t('portfolio.crisis.empty') }}
      </p>
      <ol
        v-else
        class="history"
      >
        <li
          v-for="e in crisis.history"
          :key="e.id"
        >
          <strong>{{ day(e.day) }}</strong> {{ title(e) }}
          <span v-if="e.action"> {{ $t(`portfolio.crisis.actions.${e.action}`) }}</span>
          <dl class="fields">
            <template
              v-for="(m, name) in e.metrics"
              :key="name"
            >
              <dt>{{ $t(`portfolio.crisis.metrics.${name}`) }}</dt><dd>{{ percent(m.value) }}</dd>
            </template>
            <template v-if="e.unavailable.length">
              <dt>{{ $t('portfolio.crisis.unavailable') }}</dt><dd>{{ e.unavailable.map(n => $t(`portfolio.crisis.metrics.${n}`)).join(', ') }}</dd>
            </template>
          </dl>
        </li>
      </ol>
    </template>
  </section>
</template>
<style scoped>
.badge { display: inline-block; padding: 0 var(--space-3); border: 2px solid var(--color-border); border-radius: var(--radius-lg); font-weight: var(--font-weight-bold); color: var(--color-text); background: var(--color-surface-alt); }
.level-observe { border-color: var(--color-text-muted); }
.level-review { border-color: var(--color-warning); color: var(--color-warning); }
.level-act { border-color: var(--color-negative); color: var(--color-negative); }
.history { padding-left: var(--space-6); }
.history li { margin-bottom: var(--space-3); min-width: 0; overflow-wrap: anywhere; }
dl.fields { display: grid; grid-template-columns: minmax(0, 1fr) max-content; gap: 0 var(--space-3); margin: 0; overflow-wrap: anywhere; }
dl.fields dd { margin: 0; white-space: nowrap; text-align: right; }
</style>
