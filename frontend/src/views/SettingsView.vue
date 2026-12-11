<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiGet, apiSend } from '@/api/client'

// Decimals travel as strings (never floats); the form keeps them as strings.
interface TaxProfile { church_tax_rate: string; joint: boolean; freistellungsauftrag_share: string }
interface FeeProfile {
  id: string; name: string; flat: string; percent: string; minimum: string; maximum: string | null
  savings_plan_flat: string; savings_plan_percent: string; free_savings_plans: boolean; is_example: boolean
}
interface Storage { data_dir: string; portable: boolean; portable_flag: string }

const { t } = useI18n()
const tax = ref<TaxProfile>({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
const taxMsg = ref<{ ok: boolean; text: string } | null>(null)
const fees = ref<FeeProfile[]>([])
const editing = ref<(FeeProfile & { isNew: boolean }) | null>(null)
const feeMsg = ref<{ ok: boolean; text: string } | null>(null)
const storage = ref<Storage | null>(null)
const loadError = ref(false)
const loaded = ref(false) // forms stay disabled until stored values arrived (no overwrite race)

const FEE_FIELDS = ['flat', 'percent', 'minimum', 'maximum', 'savings_plan_flat', 'savings_plan_percent'] as const

onMounted(async () => {
  try {
    ;[tax.value, fees.value, storage.value] = await Promise.all([
      apiGet<TaxProfile>('/settings/tax-profile'),
      apiGet<FeeProfile[]>('/settings/fee-profiles'),
      apiGet<Storage>('/settings/storage'),
    ])
    loaded.value = true
  } catch {
    loadError.value = true
  }
})

async function saveTax() {
  taxMsg.value = null
  try {
    tax.value = await apiSend<TaxProfile>('PUT', '/settings/tax-profile', tax.value)
    taxMsg.value = { ok: true, text: t('settings.saved') }
  } catch (e) {
    taxMsg.value = { ok: false, text: e instanceof ApiError && e.status === 422 ? t('settings.invalid') : t('settings.saveFailed') }
  }
}

function edit(p: FeeProfile) {
  feeMsg.value = null
  editing.value = { ...p, isNew: false }
}
function addProfile() {
  feeMsg.value = null
  editing.value = {
    id: '', name: '', flat: '0', percent: '0', minimum: '0', maximum: null,
    savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: false, is_example: false, isNew: true,
  }
}
function slug(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
}
async function saveFee() {
  const e = editing.value
  if (!e) return
  const id = e.isNew ? slug(e.name) : e.id
  if (!id) {
    feeMsg.value = { ok: false, text: t('settings.invalid') }
    return
  }
  const body = { ...e, maximum: e.maximum === '' ? null : e.maximum }
  try {
    const saved = await apiSend<FeeProfile>('PUT', `/settings/fee-profiles/${id}`, body)
    const i = fees.value.findIndex((p) => p.id === saved.id)
    if (i >= 0) fees.value[i] = saved
    else fees.value.push(saved)
    editing.value = null
    feeMsg.value = { ok: true, text: t('settings.saved') }
  } catch (err) {
    feeMsg.value = { ok: false, text: err instanceof ApiError && err.status === 422 ? t('settings.invalid') : t('settings.saveFailed') }
  }
}
</script>

<template>
  <div>
    <section class="card">
      <h1>{{ $t('views.settings.title') }}</h1>
      <p
        v-if="loadError"
        class="error"
        role="alert"
      >
        {{ $t('settings.loadFailed') }}
      </p>
      <p class="muted">
        {{ $t('settings.intro') }}
      </p>
    </section>

    <section
      class="card"
      aria-labelledby="tax-h"
    >
      <h2 id="tax-h">
        {{ $t('settings.tax.title') }}
      </h2>
      <form @submit.prevent="saveTax">
        <fieldset :disabled="!loaded">
          <label class="field">
            {{ $t('settings.tax.churchTax') }}
            <select v-model="tax.church_tax_rate">
              <option value="0">{{ $t('settings.tax.churchNone') }}</option>
              <option value="0.08">{{ $t('settings.tax.church8') }}</option>
              <option value="0.09">{{ $t('settings.tax.church9') }}</option>
            </select>
          </label>
          <label class="field check">
            <input
              v-model="tax.joint"
              type="checkbox"
            >
            {{ $t('settings.tax.joint') }}
          </label>
          <label class="field">
            {{ $t('settings.tax.share') }}
            <input
              v-model="tax.freistellungsauftrag_share"
              inputmode="decimal"
            >
            <span class="muted">{{ $t('settings.tax.shareHint') }}</span>
          </label>
          <button
            type="submit"
            class="primary"
          >
            {{ $t('settings.save') }}
          </button>
          <p
            v-if="taxMsg"
            :class="taxMsg.ok ? 'ok' : 'error'"
            role="status"
          >
            {{ taxMsg.text }}
          </p>
        </fieldset>
      </form>
    </section>

    <section
      class="card"
      aria-labelledby="fees-h"
    >
      <h2 id="fees-h">
        {{ $t('settings.fees.title') }}
      </h2>
      <p class="muted">
        {{ $t('settings.fees.exampleNote') }}
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{{ $t('settings.fees.name') }}</th>
              <th class="num">
                {{ $t('settings.fees.flat') }}
              </th>
              <th class="num">
                {{ $t('settings.fees.percent') }}
              </th>
              <th class="num">
                {{ $t('settings.fees.minimum') }}
              </th>
              <th class="num">
                {{ $t('settings.fees.maximum') }}
              </th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="p in fees"
              :key="p.id"
            >
              <td>
                {{ p.name }}
                <span
                  v-if="p.is_example"
                  class="muted"
                >{{ $t('settings.fees.example') }}</span>
              </td>
              <td class="num">
                {{ p.flat }}
              </td>
              <td class="num">
                {{ p.percent }}
              </td>
              <td class="num">
                {{ p.minimum }}
              </td>
              <td class="num">
                {{ p.maximum ?? '–' }}
              </td>
              <td>
                <button
                  type="button"
                  :aria-label="`${$t('settings.fees.edit')}: ${p.name}`"
                  @click="edit(p)"
                >
                  {{ $t('settings.fees.edit') }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>
        <button
          type="button"
          @click="addProfile"
        >
          {{ $t('settings.fees.add') }}
        </button>
      </p>
      <p
        v-if="feeMsg"
        :class="feeMsg.ok ? 'ok' : 'error'"
        role="status"
      >
        {{ feeMsg.text }}
      </p>
      <form
        v-if="editing"
        aria-labelledby="fee-form-h"
        @submit.prevent="saveFee"
      >
        <h3 id="fee-form-h">
          {{ editing.isNew ? $t('settings.fees.add') : $t('settings.fees.edit') }}
        </h3>
        <label class="field">
          {{ $t('settings.fees.name') }}
          <input
            v-model="editing.name"
            required
            maxlength="80"
          >
        </label>
        <label
          v-for="f in FEE_FIELDS"
          :key="f"
          class="field"
        >
          {{ $t(`settings.fees.${f}`) }}
          <input
            v-model="editing[f]"
            inputmode="decimal"
          >
        </label>
        <label class="field check">
          <input
            v-model="editing.free_savings_plans"
            type="checkbox"
          >
          {{ $t('settings.fees.free_savings_plans') }}
        </label>
        <button
          type="submit"
          class="primary"
        >
          {{ $t('settings.save') }}
        </button>
        <button
          type="button"
          @click="editing = null"
        >
          {{ $t('settings.cancel') }}
        </button>
      </form>
    </section>

    <section
      v-if="storage"
      class="card"
      aria-labelledby="storage-h"
    >
      <h2 id="storage-h">
        {{ $t('settings.storage.title') }}
      </h2>
      <dl>
        <dt>{{ $t('settings.storage.dataDir') }}</dt>
        <dd><code>{{ storage.data_dir }}</code></dd>
      </dl>
      <p>
        {{ storage.portable ? $t('settings.storage.portableOn') : $t('settings.storage.portableOff', { flag: storage.portable_flag }) }}
      </p>
    </section>
  </div>
</template>

<style scoped>
dt {
  font-weight: var(--font-weight-bold);
}
dd {
  margin: 0 0 var(--space-3);
  overflow-wrap: anywhere;
}
</style>
