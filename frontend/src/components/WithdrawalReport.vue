<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { apiGet } from '@/api/client'
import { useFormat } from '@/i18n/format'

interface Row {
  year: number | null; gross: string; net: string; proceeds: string; realised_gain: string; fees: string
  taxes: Record<string, string>; tax_total: string; start_value: string | null; end_value: string | null; rate: string | null
}
interface Report { has_plan: boolean; years: Row[]; total: Row | null; flags: string[] }
const props = defineProps<{ portfolioId: string; refresh?: string | null }>()
const report = ref<Report | null>(null)
const failed = ref(false)
const { number } = useFormat()
const money = (v: string | null | undefined) => v == null ? '–' : number(v, { style: 'currency', currency: 'EUR' })
const percent = (v: string | null | undefined) => v == null ? '–' : number(v, { style: 'percent', minimumFractionDigits: 2, maximumFractionDigits: 2 })
const code = (flag: string) => flag.split('.').pop() ?? flag
const rows = computed(() => report.value?.total ? [...report.value.years, report.value.total] : [])
async function load() {
  failed.value = false
  try { report.value = await apiGet<Report>(`/portfolios/${props.portfolioId}/withdrawals`) } catch { report.value = null; failed.value = true }
}
watch(() => [props.portfolioId, props.refresh], load)
onMounted(load)
</script>

<template>
  <section
    class="card"
    data-testid="withdrawals"
  >
    <h2>{{ $t('portfolio.withdrawals.title') }}</h2>
    <p v-if="failed">
      {{ $t('portfolio.withdrawals.failed') }}
    </p>
    <p v-else-if="report && !report.has_plan">
      {{ $t('portfolio.withdrawals.noPlan') }}
    </p>
    <p v-else-if="report && !rows.length">
      {{ $t('portfolio.withdrawals.none') }}
    </p>
    <template v-else-if="report">
      <p>{{ $t('portfolio.withdrawals.disclaimer') }}</p>
      <p
        v-for="f in report.flags"
        :key="f"
        role="status"
      >
        {{ $te(`portfolio.withdrawals.flags.${code(f)}`) ? $t(`portfolio.withdrawals.flags.${code(f)}`) : f }}
      </p>
      <div
        class="table-wrap"
        role="region"
        :aria-label="$t('portfolio.withdrawals.title')"
        tabindex="0"
      >
        <table>
          <thead>
            <tr>
              <th scope="col">
                {{ $t('portfolio.withdrawals.year') }}
              </th>
              <th
                v-for="c in ['gross', 'net', 'proceeds', 'gain', 'kapest', 'soli', 'kist', 'fees', 'rate', 'start', 'end']"
                :key="c"
                scope="col"
              >
                {{ $t(`portfolio.withdrawals.cols.${c}`) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="r in rows"
              :key="r.year ?? 'total'"
              :data-testid="`withdrawal-${r.year ?? 'total'}`"
            >
              <th scope="row">
                {{ r.year ?? $t('portfolio.withdrawals.total') }}
              </th>
              <td>{{ money(r.gross) }}</td><td>{{ money(r.net) }}</td><td>{{ money(r.proceeds) }}</td><td>{{ money(r.realised_gain) }}</td>
              <td>{{ money(r.taxes.kapest) }}</td><td>{{ money(r.taxes.soli) }}</td><td>{{ money(r.taxes.kist) }}</td><td>{{ money(r.fees) }}</td>
              <td>{{ percent(r.rate) }}</td><td>{{ money(r.start_value) }}</td><td>{{ money(r.end_value) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>
