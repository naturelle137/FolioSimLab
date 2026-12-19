<script setup lang="ts">
import InstrumentOptions from '@/components/InstrumentOptions.vue'
import type { Instrument } from '@/instruments'
import { planErrors, planRow, type PlanField, type PlanRow } from '@/savingsPlans'

// Rows of savings plans, one per instrument and amount. Shared by the wizard and the depot page.
const props = defineProps<{ instruments: Instrument[]; showErrors: boolean; startMonth: string }>()
const rows = defineModel<PlanRow[]>({ required: true })
const error = (row: PlanRow, field: PlanField) => (props.showErrors ? planErrors(row)[field] : undefined)
const errorId = (row: PlanRow, field: PlanField) => (error(row, field) ? `plan-${row.key}-${field}-error` : undefined)
const MONTHS = ['start', 'end', 'pause_start', 'pause_end'] as const
const add = () => rows.value.push(planRow({ start: props.startMonth }))
const remove = (key: number) => { rows.value = rows.value.filter((r) => r.key !== key) }
</script>

<template>
  <div class="plan-editor">
    <fieldset
      v-for="(row, n) in rows"
      :key="row.key"
      class="plan"
      data-testid="plan-row"
    >
      <legend>{{ row.id ? $t('savingsPlans.number', { id: row.id }) : $t('savingsPlans.new', { n: n + 1 }) }}</legend>
      <div class="plan-fields">
        <label class="field">{{ $t('savingsPlans.instrument') }}<select
          v-model="row.instrument_id"
          :aria-invalid="!!error(row, 'instrument_id')"
          :aria-describedby="errorId(row, 'instrument_id')"
        ><option
          disabled
          value=""
        >{{ $t('wizard.choose') }}</option><InstrumentOptions :instruments="instruments" /></select><span
          v-if="error(row, 'instrument_id')"
          :id="errorId(row, 'instrument_id')"
          class="error"
          role="alert"
        >{{ $t(`savingsPlans.errors.${error(row, 'instrument_id')}`) }}</span></label>
        <label class="field">{{ $t('savingsPlans.amount') }}<input
          v-model.trim="row.amount"
          type="text"
          inputmode="decimal"
          :aria-invalid="!!error(row, 'amount')"
          :aria-describedby="errorId(row, 'amount')"
        ><span
          v-if="error(row, 'amount')"
          :id="errorId(row, 'amount')"
          class="error"
          role="alert"
        >{{ $t(`savingsPlans.errors.${error(row, 'amount')}`) }}</span></label>
        <label class="field">{{ $t('savingsPlans.day') }}<input
          v-model.number="row.day"
          type="number"
          :aria-invalid="!!error(row, 'day')"
          :aria-describedby="errorId(row, 'day')"
        ><span
          v-if="error(row, 'day')"
          :id="errorId(row, 'day')"
          class="error"
          role="alert"
        >{{ $t(`savingsPlans.errors.${error(row, 'day')}`) }}</span></label>
        <label
          v-for="f in MONTHS"
          :key="f"
          class="field"
        >{{ $t(`savingsPlans.${f}`) }}<input
          v-model="row[f]"
          type="month"
          :aria-invalid="!!error(row, f)"
          :aria-describedby="errorId(row, f)"
        ><span
          v-if="error(row, f)"
          :id="errorId(row, f)"
          class="error"
          role="alert"
        >{{ $t(`savingsPlans.errors.${error(row, f)}`) }}</span></label>
      </div>
      <button
        type="button"
        @click="remove(row.key)"
      >
        {{ $t('savingsPlans.remove') }}
      </button>
    </fieldset>
    <p>
      <button
        type="button"
        @click="add"
      >
        {{ $t('savingsPlans.add') }}
      </button>
    </p>
  </div>
</template>

<style scoped>
.plan { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-3); margin-bottom: var(--space-3); }
.plan legend { font-weight: var(--font-weight-bold); padding: 0 var(--space-1); }
.plan-fields { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 14rem), 1fr)); gap: 0 var(--space-3); align-items: start; }
.plan-fields .field { min-width: 0; }
.plan-fields input, .plan-fields select { width: 100%; min-width: 0; box-sizing: border-box; }
</style>
