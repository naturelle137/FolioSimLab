<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet } from '@/api/client'

interface Fact { id: string; label: string; display: string }
interface Sentence { text: string; facts: string[] }
interface Explanation { source: string; sentences: Sentence[]; facts: Fact[]; fallback_reason: string | null; violations: { code: string; text: string }[] }
const props = defineProps<{ portfolioId: string; seq: number }>()
const { t, te } = useI18n()
const data = ref<Explanation | null>(null)
const failed = ref(false)
const loading = ref(false)
const isLlm = (e: Explanation) => e.source.startsWith('llm:')
const reason = (e: Explanation) => {
  const key = (e.fallback_reason ?? '').split(':')[0].replace(/^explain\./, '')
  return te(`portfolio.explain.${key}`) ? t(`portfolio.explain.${key}`) : ''
}
const cited = (e: Explanation, s: Sentence) => s.facts.map(i => e.facts.find(f => f.id === i)).filter((f): f is Fact => !!f)
async function load() {
  loading.value = true
  failed.value = false
  try {
    data.value = await apiGet<Explanation>(`/portfolios/${props.portfolioId}/decisions/${props.seq}/explanation`)
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div
    class="explanation"
    data-testid="explanation"
  >
    <button
      v-if="!data"
      type="button"
      :disabled="loading"
      @click="load"
    >
      {{ $t('portfolio.explain.show') }}
    </button>
    <p
      v-if="failed"
      role="alert"
    >
      {{ $t('portfolio.explain.failed') }}
    </p>
    <template v-if="data">
      <h4>
        {{ $t('portfolio.explain.title') }}
        <span
          class="badge"
          data-testid="explanation-source"
        >{{ isLlm(data) ? $t('portfolio.explain.sourceLlm') : $t('portfolio.explain.sourceTemplate') }}</span>
      </h4>
      <p
        v-if="reason(data)"
        class="note"
      >
        {{ reason(data) }}
      </p>
      <ul class="sentences">
        <li
          v-for="(s, i) in data.sentences"
          :key="i"
        >
          {{ s.text }}
          <details v-if="cited(data, s).length">
            <summary>{{ $t('portfolio.explain.facts', { count: cited(data, s).length }) }}</summary>
            <dl class="fields">
              <template
                v-for="f in cited(data, s)"
                :key="f.id"
              >
                <dt>{{ f.label }}</dt><dd>{{ f.display }}</dd>
              </template>
            </dl>
          </details>
        </li>
      </ul>
      <p class="note">
        {{ $t('portfolio.explain.disclaimer') }}
      </p>
    </template>
  </div>
</template>

<style scoped>
.explanation { margin-top: var(--space-3); min-width: 0; overflow-wrap: anywhere; }
.badge { display: inline-block; padding: 0 var(--space-3); border: 2px solid var(--color-border); border-radius: var(--radius-lg); font-weight: var(--font-weight-bold); font-size: inherit; color: var(--color-text); background: var(--color-surface-alt); }
.note { color: var(--color-text-muted); }
.sentences { padding-left: var(--space-4); }
dl.fields { display: grid; grid-template-columns: max-content 1fr; gap: 0 var(--space-3); margin: var(--space-2) 0; }
dl.fields dd { margin: 0; }
/* Narrow screens: value below its label, so long translated words are not split. */
@media (max-width: 480px) {
  dl.fields { grid-template-columns: minmax(0, 1fr); }
  dl.fields dd { margin: 0 0 var(--space-2) var(--space-3); }
}
</style>
