<script setup lang="ts">
import { useId } from 'vue'

// A decimal number field with its visible error. `error` is a message key; the default slot
// holds a hint below the field. The caller parses with `decimalInput` (`@/decimal`).
defineOptions({ inheritAttrs: false })
const props = defineProps<{ label: string; error?: string | null; errorId?: string }>()
const model = defineModel<string | null>({ required: true })
const generatedId = useId()
const id = () => props.errorId ?? generatedId
</script>

<template>
  <label class="field">{{ label }}<input
    v-bind="$attrs"
    v-model="model"
    type="text"
    inputmode="decimal"
    :aria-invalid="!!error"
    :aria-describedby="error ? id() : undefined"
  ><span
    v-if="error"
    :id="id()"
    class="error"
    role="alert"
  >{{ $t(error) }}</span><slot /></label>
</template>
