<script setup lang="ts">
import LabTabs from '@/components/LabTabs.vue'
import { onMounted, ref } from 'vue'
import { apiGet } from '@/api/client'
import ForecastPanel from '@/components/ForecastPanel.vue'

interface Model {
  model_id: string; version: number; kind: string; status: string; training_start: string
  training_end: string; benchmark_id: string; feature_set_id: string; metrics: Record<string, string>
}
interface Promotion { status: string; gate_results: Record<string, boolean>; reason: string; created_at: string }
interface ModelDetail extends Model {
  hyperparameters: Record<string, unknown>; code_version: string; artifact_sha256: string; history: Promotion[]
}
interface Benchmark {
  id: string; version: number; kind: string; instruments: string[]; rebalancing: string
  currency: string; content_hash: string; registered_at: string
}
interface Stat { n: number; mean: string | null; std: string | null }
interface Report {
  file: string; config_hash: string; benchmark: string | null; feature_snapshot_id: string | null
  fold_count: number; aggregate: Record<string, Stat>
}

const models = ref<Model[]>([])
const benchmarks = ref<Benchmark[]>([])
const reports = ref<Report[]>([])
const unreadable = ref<string[]>([])
const detail = ref<ModelDetail | null>(null)
const loaded = ref(false)
const failed = ref(false)
const detailFailed = ref(false)

const dash = '–'
const metrics = (m: Record<string, string>) => Object.entries(m).map(([k, v]) => `${k} ${v}`).join(', ') || '–'

async function open(m: Model) {
  detailFailed.value = false
  try {
    detail.value = await apiGet<ModelDetail>(`/research/models/${encodeURIComponent(m.model_id)}/${m.version}`)
  } catch {
    detail.value = null
    detailFailed.value = true
  }
}

onMounted(async () => {
  try {
    const [m, b, r] = await Promise.all([
      apiGet<Model[]>('/research/models'),
      apiGet<Benchmark[]>('/research/benchmarks'),
      apiGet<{ reports: Report[]; unreadable: string[] }>('/research/reports'),
    ])
    models.value = m
    benchmarks.value = b
    reports.value = r.reports
    unreadable.value = r.unreadable
  } catch {
    failed.value = true
  }
  loaded.value = true
})
</script>

<template>
  <div>
    <LabTabs />
    <section class="card">
      <h1>{{ $t('views.research.title') }}</h1>
      <p class="muted">
        {{ $t('research.intro') }}
      </p>
      <p
        v-if="failed"
        class="error"
        role="alert"
      >
        {{ $t('research.loadFailed') }}
      </p>
      <p
        v-else-if="loaded && !models.length && !benchmarks.length && !reports.length"
        class="muted"
      >
        {{ $t('research.empty') }}
      </p>
    </section>

    <template v-if="loaded && !failed">
      <section
        class="card"
        aria-labelledby="models-h"
      >
        <h2 id="models-h">
          {{ $t('research.models.title') }}
        </h2>
        <p
          v-if="!models.length"
          class="muted"
        >
          {{ $t('research.models.empty') }}
        </p>
        <div
          v-else
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <thead>
              <tr>
                <th>{{ $t('research.col.model') }}</th>
                <th class="num">
                  {{ $t('research.col.version') }}
                </th>
                <th>{{ $t('research.col.kind') }}</th>
                <th>{{ $t('research.col.status') }}</th>
                <th>{{ $t('research.col.training') }}</th>
                <th>{{ $t('research.col.metrics') }}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="m in models"
                :key="`${m.model_id}@${m.version}`"
              >
                <td>{{ m.model_id }}</td>
                <td class="num">
                  {{ m.version }}
                </td>
                <td>{{ m.kind }}</td>
                <td :class="m.status === 'champion' ? 'ok' : 'muted'">
                  {{ $t(`research.status.${m.status}`) }}
                </td>
                <td>{{ `${m.training_start} – ${m.training_end}` }}</td>
                <td>{{ metrics(m.metrics) }}</td>
                <td>
                  <button
                    type="button"
                    :aria-label="$t('research.models.details', { id: m.model_id, version: m.version })"
                    @click="open(m)"
                  >
                    {{ $t('research.models.detailsShort') }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p
          v-if="detailFailed"
          class="error"
          role="alert"
        >
          {{ $t('research.models.detailFailed') }}
        </p>
      </section>

      <section
        v-if="detail"
        class="card"
        aria-labelledby="detail-h"
      >
        <h2 id="detail-h">
          {{ $t('research.detail.title', { id: detail.model_id, version: detail.version }) }}
        </h2>
        <dl class="facts">
          <dt>{{ $t('research.detail.benchmark') }}</dt>
          <dd>{{ detail.benchmark_id }}</dd>
          <dt>{{ $t('research.detail.featureSet') }}</dt>
          <dd>{{ detail.feature_set_id }}</dd>
          <dt>{{ $t('research.detail.codeVersion') }}</dt>
          <dd>{{ detail.code_version }}</dd>
          <dt>{{ $t('research.detail.artifact') }}</dt>
          <dd class="hash">
            {{ detail.artifact_sha256 }}
          </dd>
          <dt>{{ $t('research.detail.hyperparameters') }}</dt>
          <dd class="hash">
            {{ JSON.stringify(detail.hyperparameters) }}
          </dd>
        </dl>
        <h3>{{ $t('research.detail.history') }}</h3>
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <thead>
              <tr>
                <th>{{ $t('research.col.status') }}</th>
                <th>{{ $t('research.col.when') }}</th>
                <th>{{ $t('research.col.gates') }}</th>
                <th>{{ $t('research.col.reason') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(e, i) in detail.history"
                :key="i"
              >
                <td>{{ $t(`research.status.${e.status}`) }}</td>
                <td>{{ e.created_at }}</td>
                <td>
                  <span
                    v-for="(ok, gate) in e.gate_results"
                    :key="gate"
                    :class="ok ? 'ok' : 'error'"
                  >{{ `${gate}: ${ok ? $t('research.gate.passed') : $t('research.gate.failed')}` }}<br></span>
                  <span v-if="!Object.keys(e.gate_results).length">{{ dash }}</span>
                </td>
                <td>{{ e.reason }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section
        class="card"
        aria-labelledby="bench-h"
      >
        <h2 id="bench-h">
          {{ $t('research.benchmarks.title') }}
        </h2>
        <p
          v-if="!benchmarks.length"
          class="muted"
        >
          {{ $t('research.benchmarks.empty') }}
        </p>
        <div
          v-else
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <thead>
              <tr>
                <th>{{ $t('research.col.benchmark') }}</th>
                <th class="num">
                  {{ $t('research.col.version') }}
                </th>
                <th>{{ $t('research.col.kind') }}</th>
                <th>{{ $t('research.col.instruments') }}</th>
                <th>{{ $t('research.col.registered') }}</th>
                <th>{{ $t('research.col.hash') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="b in benchmarks"
                :key="`${b.id}@${b.version}`"
              >
                <td>{{ b.id }}</td>
                <td class="num">
                  {{ b.version }}
                </td>
                <td>{{ b.kind }}</td>
                <td>{{ b.instruments.join(', ') }}</td>
                <td>{{ b.registered_at.slice(0, 10) }}</td>
                <td class="hash">
                  {{ b.content_hash.slice(0, 12) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section
        class="card"
        aria-labelledby="reports-h"
      >
        <h2 id="reports-h">
          {{ $t('research.reports.title') }}
        </h2>
        <p
          v-if="!reports.length"
          class="muted"
        >
          {{ $t('research.reports.empty') }}
        </p>
        <div
          v-else
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <thead>
              <tr>
                <th>{{ $t('research.col.report') }}</th>
                <th>{{ $t('research.col.benchmark') }}</th>
                <th>{{ $t('research.col.snapshot') }}</th>
                <th class="num">
                  {{ $t('research.col.folds') }}
                </th>
                <th class="num">
                  {{ $t('research.col.twr') }}
                </th>
                <th class="num">
                  {{ $t('research.col.excess') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in reports"
                :key="r.file"
              >
                <td>{{ r.file }} <span class="muted hash">{{ r.config_hash.slice(0, 8) }}</span></td>
                <td>{{ r.benchmark ?? '–' }}</td>
                <td class="hash">
                  {{ r.feature_snapshot_id ?? '–' }}
                </td>
                <td class="num">
                  {{ r.fold_count }}
                </td>
                <td class="num">
                  {{ r.aggregate.twr?.mean ?? '–' }}
                </td>
                <td class="num">
                  {{ r.aggregate.excess_twr_vs_benchmark?.mean ?? '–' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <ul
          v-if="unreadable.length"
          class="error"
        >
          <li
            v-for="f in unreadable"
            :key="f"
          >
            {{ $t('research.reports.unreadable', { file: f }) }}
          </li>
        </ul>
      </section>
    </template>
    <ForecastPanel />
  </div>
</template>

<style scoped>
.facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: var(--space-1) var(--space-4);
  margin: 0 0 var(--space-4);
}
.facts dt {
  color: var(--color-text-muted);
}
.facts dd {
  margin: 0;
}
.hash {
  font-family: var(--font-family-mono);
  font-size: var(--font-size-sm);
  overflow-wrap: anywhere;
}
</style>
