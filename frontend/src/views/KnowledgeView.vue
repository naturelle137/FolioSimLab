<script setup lang="ts">
import LabTabs from '@/components/LabTabs.vue'
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiGet, apiSend, apiUpload } from '@/api/client'
import KnowledgeFacts, { type KFact } from '@/components/KnowledgeFacts.vue'
import { segments, snippetParts } from '@/knowledge/highlight'

interface Doc { sha256: string; title: string; entity_id: string; available_at: string }
interface Section { ordinal: number; heading: string | null; text: string; char_start: number; char_end: number }
interface Detail extends Doc { sections: Section[]; facts: (KFact & { char_start: number; char_end: number })[] }
interface Hit { document_sha256: string; title: string; section_ordinal: number; heading: string | null; snippet: string }
interface Job { job_id: string; state: 'running' | 'done' | 'failed'; done_days: number; total_days: number; error_key: string | null; result: Record<string, number> | null }
interface Llm { status: string; reason: string | null }

const { t, te } = useI18n()
const docs = ref<Doc[]>([])
const detail = ref<Detail | null>(null)
const llm = ref<Llm | null>(null)
const loaded = ref(false)
const failed = ref(false)
const detailFailed = ref(false)
const selectedFact = ref<string | null>(null)
const activeSection = ref<number | null>(null)

const file = ref<File | null>(null)
const entity = ref('')
const published = ref('')
const importMsg = ref<{ text: string; error: boolean } | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)

const query = ref('')
const hits = ref<Hit[] | null>(null)
const searchError = ref('')

const job = ref<Job | null>(null)
const extractError = ref('')
let timer: ReturnType<typeof setTimeout> | undefined

const day = (iso: string) => iso.slice(0, 10)
const errorText = (e: unknown) => {
  const k = e instanceof ApiError ? e.message.split('.').pop() ?? '' : ''
  return te(`knowledge.error.${k}`) ? t(`knowledge.error.${k}`) : t('knowledge.error.unknown')
}

const running = computed(() => job.value?.state === 'running')
const blocked = computed(() => !llm.value || llm.value.status !== 'ready')
const llmState = computed(() => (llm.value ? t(`settings.llm.state.${llm.value.status}`) : '–'))
/** A span is only highlighted where the section really holds the quote (rejected proposals may not). */
const found = (f: Detail['facts'][number]) => {
  const s = detail.value?.sections.find((x) => x.ordinal === f.section_ordinal)
  return !!s && f.char_start >= s.char_start && f.char_end <= s.char_end && s.text.slice(f.char_start - s.char_start, f.char_end - s.char_start) === f.quote
}
const spans = computed(() => (detail.value?.facts ?? []).filter(found).map((f) => ({ id: f.id, start: f.char_start, end: f.char_end })))
const unmatched = computed(() => {
  const f = detail.value?.facts.find((x) => x.id === selectedFact.value)
  return f && !found(f) ? f : null
})
const factById = (id: string) => detail.value?.facts.find((f) => f.id === id)

async function loadDocs() {
  docs.value = await apiGet<Doc[]>('/knowledge/documents')
}
async function open(sha: string, section: number | null = null) {
  detailFailed.value = false
  selectedFact.value = null
  try {
    detail.value = await apiGet<Detail>(`/knowledge/documents/${encodeURIComponent(sha)}`)
  } catch {
    detail.value = null
    detailFailed.value = true
    return
  }
  await focusSection(section)
}
async function focusSection(ordinal: number | null) {
  activeSection.value = ordinal
  if (ordinal === null) return
  await nextTick()
  document.getElementById(`section-${ordinal}`)?.scrollIntoView({ block: 'nearest' })
}
async function showEvidence(f: KFact) {
  selectedFact.value = f.id
  await focusSection(f.section_ordinal)
}

async function doImport() {
  importMsg.value = null
  if (!file.value || !entity.value.trim() || !published.value) {
    importMsg.value = { text: t('knowledge.import.missing'), error: true }
    return
  }
  const when = new Date(published.value).toISOString()
  try {
    const r = await apiUpload<Doc & { created: boolean }>(
      '/knowledge/documents',
      { entity: entity.value.trim(), available_at: when, published_at: when, filename: file.value.name },
      file.value,
    )
    importMsg.value = { text: t(r.created ? 'knowledge.import.done' : 'knowledge.import.unchanged', { title: r.title }), error: false }
    file.value = null
    if (fileInput.value) fileInput.value.value = ''
    await loadDocs()
    await open(r.sha256)
  } catch (e) {
    importMsg.value = { text: errorText(e), error: true }
  }
}

async function doSearch() {
  searchError.value = ''
  hits.value = null
  if (!query.value.trim()) return
  try {
    hits.value = await apiGet<Hit[]>(`/knowledge/search?q=${encodeURIComponent(query.value)}`)
  } catch (e) {
    searchError.value = e instanceof ApiError && e.message === 'knowledge.query_empty' ? errorText(e) : t('knowledge.search.failed')
  }
}

async function extract() {
  if (!detail.value) return
  extractError.value = ''
  try {
    job.value = await apiSend<Job>('POST', `/knowledge/documents/${encodeURIComponent(detail.value.sha256)}/extract`)
    await poll()
  } catch (e) {
    extractError.value = errorText(e)
  }
}
async function poll() {
  if (!job.value) return
  try {
    job.value = await apiGet<Job>(`/jobs/${job.value.job_id}`)
  } catch {
    extractError.value = t('knowledge.extract.failed')
    return
  }
  if (job.value.state === 'running') timer = setTimeout(poll, 500)
  else if (job.value.state === 'done' && detail.value) await open(detail.value.sha256, activeSection.value)
  else if (job.value.state === 'failed') extractError.value = errorText(new ApiError(0, job.value.error_key ?? ''))
}

onMounted(async () => {
  try {
    ;[docs.value, llm.value] = await Promise.all([apiGet<Doc[]>('/knowledge/documents'), apiGet<Llm>('/llm/status')])
  } catch {
    failed.value = true
  }
  loaded.value = true
})
onUnmounted(() => clearTimeout(timer))
</script>

<template>
  <div>
    <LabTabs />
    <section class="card">
      <h1>{{ $t('views.knowledge.title') }}</h1>
      <p class="muted">
        {{ $t('knowledge.intro') }}
      </p>
      <p
        v-if="failed"
        class="error"
        role="alert"
      >
        {{ $t('knowledge.loadFailed') }}
      </p>
    </section>

    <template v-if="loaded && !failed">
      <section
        class="card"
        aria-labelledby="docs-h"
      >
        <h2 id="docs-h">
          {{ $t('knowledge.documents.title') }}
        </h2>
        <p
          v-if="!docs.length"
          class="muted"
        >
          {{ $t('knowledge.documents.empty') }}
        </p>
        <div
          v-else
          class="table-wrap"
          tabindex="0"
        >
          <table data-testid="docs-table">
            <thead>
              <tr>
                <th>{{ $t('knowledge.documents.colTitle') }}</th>
                <th>{{ $t('knowledge.documents.colEntity') }}</th>
                <th>{{ $t('knowledge.documents.colAvailable') }}</th>
                <th>{{ $t('knowledge.documents.colHash') }}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="d in docs"
                :key="d.sha256"
              >
                <td>{{ d.title }}</td>
                <td>{{ d.entity_id }}</td>
                <td>{{ day(d.available_at) }}</td>
                <td><code>{{ d.sha256.slice(0, 8) }}</code></td>
                <td>
                  <button
                    type="button"
                    :aria-label="$t('knowledge.documents.openLabel', { title: d.title })"
                    @click="open(d.sha256)"
                  >
                    {{ $t('knowledge.documents.open') }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section
        class="card"
        aria-labelledby="import-h"
      >
        <h2 id="import-h">
          {{ $t('knowledge.import.title') }}
        </h2>
        <form
          class="import"
          @submit.prevent="doImport"
        >
          <label class="field">
            {{ $t('knowledge.import.file') }}
            <input
              ref="fileInput"
              type="file"
              accept=".html,.htm,.txt,.md,text/html,text/plain"
              @change="file = ($event.target as HTMLInputElement).files?.[0] ?? null"
            >
          </label>
          <label class="field">
            {{ $t('knowledge.import.entity') }}
            <input
              v-model="entity"
              type="text"
              maxlength="100"
            >
            <small class="muted">{{ $t('knowledge.import.entityHint') }}</small>
          </label>
          <label class="field">
            {{ $t('knowledge.import.published') }}
            <input
              v-model="published"
              type="datetime-local"
            >
          </label>
          <button
            type="submit"
            class="primary"
          >
            {{ $t('knowledge.import.submit') }}
          </button>
        </form>
        <p
          v-if="importMsg"
          :class="importMsg.error ? 'error' : 'ok'"
          :role="importMsg.error ? 'alert' : 'status'"
        >
          {{ importMsg.text }}
        </p>
      </section>

      <section
        class="card"
        aria-labelledby="search-h"
      >
        <h2 id="search-h">
          {{ $t('knowledge.search.title') }}
        </h2>
        <form
          class="search"
          role="search"
          @submit.prevent="doSearch"
        >
          <label class="field">
            {{ $t('knowledge.search.query') }}
            <input
              v-model="query"
              type="search"
            >
          </label>
          <button type="submit">
            {{ $t('knowledge.search.submit') }}
          </button>
        </form>
        <p
          v-if="searchError"
          class="error"
          role="alert"
        >
          {{ searchError }}
        </p>
        <p
          v-else-if="hits && !hits.length"
          class="muted"
        >
          {{ $t('knowledge.search.empty') }}
        </p>
        <ul
          v-if="hits?.length"
          class="hits"
          data-testid="hits"
        >
          <li
            v-for="h in hits"
            :key="`${h.document_sha256}-${h.section_ordinal}`"
          >
            <button
              type="button"
              class="hit"
              :aria-label="$t('knowledge.search.hitLabel', { title: h.title, section: h.heading ?? $t('knowledge.search.section', { n: h.section_ordinal }) })"
              @click="open(h.document_sha256, h.section_ordinal)"
            >
              <strong>{{ h.title }}</strong>
              <span class="muted">{{ $t('knowledge.search.hitSuffix', { section: h.heading ?? $t('knowledge.search.section', { n: h.section_ordinal }) }) }}</span>
              <span class="snip">
                <template
                  v-for="(p, i) in snippetParts(h.snippet)"
                  :key="i"
                >
                  <mark
                    v-if="p.hit"
                    v-text="p.text"
                  />
                  <span
                    v-else
                    v-text="p.text"
                  />
                </template>
              </span>
            </button>
          </li>
        </ul>
      </section>

      <section
        class="card"
        aria-labelledby="detail-h"
      >
        <p
          v-if="detailFailed"
          class="error"
          role="alert"
        >
          {{ $t('knowledge.detail.loadFailed') }}
        </p>
        <p
          v-else-if="!detail"
          class="muted"
        >
          {{ $t('knowledge.detail.noDoc') }}
        </p>
        <template v-else>
          <h2 id="detail-h">
            {{ $t('knowledge.detail.title', { title: detail.title }) }}
          </h2>
          <p class="muted">
            {{ $t('knowledge.detail.meta', { entity: detail.entity_id, date: day(detail.available_at), hash: detail.sha256.slice(0, 8) }) }}
          </p>

          <div class="extract">
            <button
              type="button"
              class="primary"
              data-testid="extract"
              :disabled="blocked || running"
              @click="extract"
            >
              {{ $t('knowledge.extract.action') }}
            </button>
            <span
              data-testid="llm-state"
              class="muted"
            >{{ $t('knowledge.extract.llm', { state: llmState }) }}</span>
          </div>
          <p
            v-if="blocked"
            class="muted"
            data-testid="extract-blocked"
          >
            {{ $t('knowledge.extract.blocked', { state: llmState }) }}
            <RouterLink to="/einstellungen">
              {{ $t('knowledge.extract.setup') }}
            </RouterLink>
          </p>
          <p
            v-if="running"
            role="status"
          >
            <label>
              {{ $t('knowledge.extract.running') }}
              <progress :aria-label="$t('knowledge.extract.progress')" />
            </label>
          </p>
          <p
            v-else-if="job?.state === 'done' && job.result"
            class="ok"
            role="status"
          >
            {{ $t('knowledge.extract.done', { accepted: job.result.accepted ?? 0, rejected: job.result.rejected ?? 0, duplicate: job.result.duplicate ?? 0, invalid: job.result.invalid ?? 0 }) }}
          </p>
          <p
            v-if="extractError"
            class="error"
            role="alert"
          >
            {{ extractError }}
          </p>

          <h3>{{ $t('knowledge.facts.title') }}</h3>
          <p
            v-if="!detail.facts.length"
            class="muted"
          >
            {{ $t('knowledge.facts.empty') }}
          </p>
          <KnowledgeFacts
            v-else
            :facts="detail.facts"
            :selected="selectedFact"
            @select="showEvidence"
          />

          <p
            v-if="unmatched"
            class="error"
            data-testid="quote-unmatched"
          >
            {{ $t('knowledge.facts.unmatched', { quote: unmatched.quote }) }}
          </p>

          <h3>{{ $t('knowledge.detail.sections') }}</h3>
          <p
            v-if="!detail.sections.length"
            class="muted"
          >
            {{ $t('knowledge.detail.noSections') }}
          </p>
          <article
            v-for="s in detail.sections"
            :id="`section-${s.ordinal}`"
            :key="s.ordinal"
            class="section"
            :class="{ focus: s.ordinal === activeSection }"
          >
            <h4 v-if="s.heading">
              {{ s.heading }}
            </h4>
            <p class="text">
              <template
                v-for="(seg, i) in segments(s.text, s.char_start, spans)"
                :key="i"
              >
                <mark
                  v-if="seg.ids.length"
                  :data-status="factById(seg.ids[0])?.status"
                  :class="{ active: selectedFact !== null && seg.ids.includes(selectedFact) }"
                  data-testid="quote"
                  v-text="seg.text"
                />
                <span
                  v-else
                  v-text="seg.text"
                />
              </template>
            </p>
          </article>
        </template>
      </section>
    </template>
  </div>
</template>

<style scoped>
.import,
.search,
.extract {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: var(--space-3);
}
.import .field,
.search .field {
  margin-bottom: 0;
  max-width: 100%;
}
.import input,
.search input {
  box-sizing: border-box;
  max-width: 100%;
}
.extract {
  align-items: center;
  margin-bottom: var(--space-3);
}
.hits {
  list-style: none;
  padding: 0;
  margin: var(--space-3) 0 0;
}
.hit {
  display: block;
  width: 100%;
  text-align: left;
  margin-bottom: var(--space-2);
  overflow-wrap: anywhere;
}
.snip {
  display: block;
}
.section {
  border-left: 3px solid var(--color-border);
  padding-left: var(--space-3);
  margin-bottom: var(--space-4);
}
.section.focus {
  border-left-color: var(--color-primary-text);
}
.section h4 {
  margin: 0 0 var(--space-1);
}
.text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 0;
}
mark {
  background: var(--color-surface-alt);
  color: var(--color-text);
  border-bottom: 2px solid var(--color-warning);
}
mark[data-status='accepted'] {
  border-bottom-color: var(--color-positive);
}
mark[data-status='rejected'] {
  border-bottom-color: var(--color-negative);
}
mark.active {
  outline: 2px solid var(--color-focus);
}
code {
  font-family: var(--font-family-mono);
}
progress {
  margin-left: var(--space-2);
}
</style>
