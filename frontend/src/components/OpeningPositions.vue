<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiSend } from '@/api/client'
import { openingErrors, openingRow, type OpeningRow } from '@/opening'
import type { Instrument } from '@/instruments'

const props = defineProps<{ instruments: Instrument[]; startDate: string; showErrors: boolean }>()
const rows = defineModel<OpeningRow[]>({ required: true })
const { t } = useI18n()
const csvError = ref('')
const known = computed(() => props.instruments.filter((i) => i.isin && i.simulatable !== false))
const errors = computed(() => openingErrors(rows.value, known.value, props.startDate))
const nameOf = (isin: string) => known.value.find((i) => i.isin === isin.trim().toUpperCase())?.name

const add = () => rows.value.push(openingRow())
const remove = (n: number) => rows.value.splice(n, 1)

async function importCsv(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  csvError.value = ''
  try {
    const parsed = await apiSend<{ isin: string; quantity: string; avg_cost: string; acquired: string | null }[]>('POST', '/opening-positions/csv', { csv: await file.text() })
    // A file replaces untouched rows and is added to the entered ones.
    rows.value = [...rows.value.filter((r) => r.isin || r.quantity || r.avg_cost),
      ...parsed.map((p) => ({ ...openingRow(), isin: p.isin, quantity: p.quantity, avg_cost: p.avg_cost, acquired: p.acquired ?? '' }))]
  } catch (e) {
    const match = e instanceof ApiError ? /^opening\.csv_invalid:(\d+):(\w+)$/.exec(e.message) : null
    csvError.value = match ? t('opening.csvInvalid', { line: match[1], problem: t(`opening.csvCodes.${match[2]}`) }) : t('opening.csvFailed')
  }
  input.value = ''
}
</script>

<template>
  <div
    class="opening"
    data-testid="opening"
  >
    <p>{{ $t('opening.intro') }}</p>
    <label class="field">{{ $t('opening.csv') }}<input
      type="file"
      accept=".csv,text/csv"
      data-testid="opening-csv"
      @change="importCsv"
    ></label>
    <p class="muted">
      {{ $t('opening.csvFormat') }}
    </p>
    <p
      v-if="csvError"
      class="error"
      role="alert"
    >
      {{ csvError }}
    </p>
    <datalist id="opening-isins">
      <option
        v-for="i in known"
        :key="i.instrument_id"
        :value="i.isin ?? ''"
      >
        {{ i.name }}
      </option>
    </datalist>
    <fieldset
      v-for="(row, n) in rows"
      :key="row.key"
      class="position"
    >
      <legend>{{ $t(nameOf(row.isin) ? 'opening.positionNamed' : 'opening.position', { n: n + 1, name: nameOf(row.isin) }) }}</legend>
      <div class="grid">
        <label class="field">{{ $t('opening.isin') }}<input
          v-model.trim="row.isin"
          type="text"
          list="opening-isins"
          autocomplete="off"
          :aria-invalid="showErrors && !!errors[n]?.isin"
        ><span
          v-if="showErrors && errors[n]?.isin"
          class="error"
          role="alert"
        >{{ $t(`opening.errors.${errors[n]!.isin}`) }}</span></label>
        <label class="field">{{ $t('opening.quantity') }}<input
          v-model.trim="row.quantity"
          type="text"
          inputmode="decimal"
          :aria-invalid="showErrors && !!errors[n]?.quantity"
        ><span
          v-if="showErrors && errors[n]?.quantity"
          class="error"
          role="alert"
        >{{ $t(`opening.errors.${errors[n]!.quantity}`) }}</span></label>
        <label class="field">{{ $t('opening.avgCost') }}<input
          v-model.trim="row.avg_cost"
          type="text"
          inputmode="decimal"
          :aria-invalid="showErrors && !!errors[n]?.avg_cost"
        ><span
          v-if="showErrors && errors[n]?.avg_cost"
          class="error"
          role="alert"
        >{{ $t(`opening.errors.${errors[n]!.avg_cost}`) }}</span></label>
        <label class="field">{{ $t('opening.acquired') }}<input
          v-model="row.acquired"
          type="date"
          :aria-invalid="showErrors && !!errors[n]?.acquired"
        ><span
          v-if="showErrors && errors[n]?.acquired"
          class="error"
          role="alert"
        >{{ $t(`opening.errors.${errors[n]!.acquired}`) }}</span></label>
      </div>
      <label class="field check"><input
        v-model="row.locked"
        type="checkbox"
      >{{ $t('opening.notTradable') }}</label>
      <label
        v-if="row.locked"
        class="field"
      >{{ $t('opening.manualPrice') }}<input
        v-model.trim="row.manual_price"
        type="text"
        inputmode="decimal"
        :aria-invalid="showErrors && !!errors[n]?.manual_price"
      ><span
        v-if="showErrors && errors[n]?.manual_price"
        class="error"
        role="alert"
      >{{ $t(`opening.errors.${errors[n]!.manual_price}`) }}</span></label>
      <button
        v-if="rows.length > 1"
        type="button"
        @click="remove(n)"
      >
        {{ $t('opening.remove', { n: n + 1 }) }}
      </button>
    </fieldset>
    <button
      type="button"
      @click="add"
    >
      {{ $t('opening.add') }}
    </button>
    <p class="muted">
      {{ $t('opening.notes') }}
    </p>
  </div>
</template>

<style scoped>
.opening { margin-bottom: var(--space-4); }
.position { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-3); margin-bottom: var(--space-3); }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr)); gap: 0 var(--space-3); align-items: start; }
.grid input { min-width: 0; }
input[type='file'] { min-width: 0; max-width: 100%; }
</style>
