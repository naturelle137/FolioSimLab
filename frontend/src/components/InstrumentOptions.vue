<script setup lang="ts">
import { computed } from 'vue'
import { canSimulate, instrumentLabel, type Instrument } from '@/instruments'

// Options of an instrument `<select>`; the reason is the group heading so that list boxes do not cut it off.
const props = defineProps<{ instruments: Instrument[] }>()
const choosable = computed(() => props.instruments.filter(canSimulate))
const blocked = computed(() => props.instruments.filter((i) => !canSimulate(i)))
</script>

<template>
  <option
    v-for="i in choosable"
    :key="i.instrument_id"
    :value="i.instrument_id"
  >
    {{ instrumentLabel(i) }}
  </option>
  <optgroup
    v-if="blocked.length"
    :label="$t('instrument.foreign')"
  >
    <option
      v-for="i in blocked"
      :key="i.instrument_id"
      :value="i.instrument_id"
      disabled
    >
      {{ instrumentLabel(i) }}
    </option>
  </optgroup>
</template>
