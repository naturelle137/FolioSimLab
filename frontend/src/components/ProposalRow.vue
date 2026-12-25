<script setup lang="ts">
import { ref, useId, watch } from 'vue'

/** One proposal of the compact list: title, trigger, tax effect, answer; details on demand (#403). */
const props = defineProps<{
  title: string
  trigger: string
  tax?: string
  statusText?: string
  /** Offer Annehmen/Ablehnen; both ask for a reason first. */
  answerable?: boolean
  busy?: boolean
  error?: string
  /** The record was answered: its details (what to do next) open. */
  answered?: boolean
  expandable?: boolean
}>()
const emit = defineEmits<{ respond: [action: 'accepted' | 'dismissed', reason: string] }>()
const id = useId()
const open = ref(false)
const action = ref<'accepted' | 'dismissed' | null>(null)
const reason = ref('')
function send() {
  if (action.value && reason.value.trim()) emit('respond', action.value, reason.value.trim())
}
watch(() => props.answered, (now) => { if (now) { open.value = true; action.value = null } })
</script>

<template>
  <article class="proposal-row">
    <div class="head">
      <h3>{{ title }}</h3>
      <strong
        v-if="statusText"
        class="status"
      >{{ statusText }}</strong>
    </div>
    <p>{{ trigger }}</p>
    <p
      v-if="tax"
      class="tax"
    >
      {{ tax }}
    </p>
    <p
      v-if="error"
      role="alert"
    >
      {{ error }}
    </p>
    <div
      v-if="answerable || expandable"
      class="actions"
    >
      <template v-if="answerable">
        <button
          type="button"
          :aria-pressed="action === 'accepted'"
          :disabled="busy"
          @click="action = 'accepted'"
        >
          {{ $t('proposals.accept') }}
        </button>
        <button
          type="button"
          :aria-pressed="action === 'dismissed'"
          :disabled="busy"
          @click="action = 'dismissed'"
        >
          {{ $t('proposals.dismiss') }}
        </button>
      </template>
      <button
        v-if="expandable"
        type="button"
        class="toggle"
        :aria-expanded="open"
        :aria-controls="`${id}-details`"
        @click="open = !open"
      >
        {{ $t(open ? 'proposals.hide' : 'proposals.details') }}
      </button>
    </div>
    <form
      v-if="answerable && action"
      @submit.prevent="send"
    >
      <label :for="`${id}-reason`">{{ $t('proposals.reason') }}</label>
      <textarea
        :id="`${id}-reason`"
        v-model="reason"
        maxlength="2000"
        rows="2"
        required
      />
      <div class="actions">
        <button
          type="submit"
          :disabled="busy || !reason.trim()"
        >
          {{ $t(action === 'accepted' ? 'proposals.confirmAccept' : 'proposals.confirmDismiss') }}
        </button>
        <button
          type="button"
          @click="action = null"
        >
          {{ $t('proposals.cancel') }}
        </button>
      </div>
    </form>
    <div
      v-show="open"
      :id="`${id}-details`"
      class="details"
    >
      <slot />
    </div>
  </article>
</template>

<style scoped>
.proposal-row { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); margin-block: var(--space-2); overflow-wrap: anywhere; }
.head { display: flex; flex-wrap: wrap; gap: var(--space-1) var(--space-3); align-items: baseline; justify-content: space-between; }
h3 { margin: 0; font-size: var(--font-size-md, 1rem); }
.status { font-size: var(--font-size-sm, 0.875rem); }
p { margin: var(--space-1) 0; }
.tax { color: var(--color-text-muted); }
.actions { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-2); }
.actions button[aria-pressed='true'] { font-weight: var(--font-weight-bold); }
form { display: grid; gap: var(--space-2); justify-items: start; margin-top: var(--space-2); }
textarea { width: min(100%, 32rem); max-width: 100%; }
.details { border-top: 1px solid var(--color-border); margin-top: var(--space-3); }
</style>
