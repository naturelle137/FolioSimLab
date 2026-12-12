<script setup lang="ts">
import { useI18n } from 'vue-i18n'

export interface KFact {
  id: string
  field: string
  value: string
  unit: string | null
  period: string
  method: string
  status: 'proposed' | 'accepted' | 'rejected'
  reason_key: string | null
  section_ordinal: number
  quote: string
}
defineProps<{ facts: KFact[]; selected: string | null }>()
defineEmits<{ select: [fact: KFact] }>()

const { t, te } = useI18n()
/** `knowledge.reject.xbrl_mismatch` and `knowledge.quote_mismatch` both map to `knowledge.reason.<last part>`. */
function reason(key: string | null): string {
  if (!key) return '–'
  const k = `knowledge.reason.${key.split('.').pop()}`
  return te(k) ? t(k) : key
}
</script>

<template>
  <div
    class="table-wrap"
    tabindex="0"
  >
    <table data-testid="facts-table">
      <thead>
        <tr>
          <th>{{ $t('knowledge.facts.colField') }}</th>
          <th class="num">
            {{ $t('knowledge.facts.colValue') }}
          </th>
          <th>{{ $t('knowledge.facts.colUnit') }}</th>
          <th>{{ $t('knowledge.facts.colPeriod') }}</th>
          <th>{{ $t('knowledge.facts.colMethod') }}</th>
          <th>{{ $t('knowledge.facts.colStatus') }}</th>
          <th>{{ $t('knowledge.facts.colReason') }}</th>
          <th />
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="f in facts"
          :key="f.id"
          :class="{ active: f.id === selected }"
          :data-status="f.status"
        >
          <td>{{ f.field }}</td>
          <td class="num">
            {{ f.value }}
          </td>
          <td>{{ f.unit ?? '–' }}</td>
          <td>{{ f.period }}</td>
          <td>{{ f.method }}</td>
          <td :class="f.status === 'accepted' ? 'ok' : f.status === 'rejected' ? 'error' : 'muted'">
            {{ $t(`knowledge.facts.status.${f.status}`) }}
          </td>
          <td>{{ reason(f.reason_key) }}</td>
          <td>
            <button
              type="button"
              :aria-pressed="f.id === selected"
              :aria-label="$t('knowledge.facts.evidenceLabel', { field: f.field, period: f.period })"
              @click="$emit('select', f)"
            >
              {{ $t('knowledge.facts.evidence') }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
tr.active td {
  background: var(--color-surface-alt);
}
</style>
