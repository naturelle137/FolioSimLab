<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { apiSend } from '@/api/client'

/** Actions menu of one portfolio: rename, change type, archive / restore, delete (#359). */
const props = defineProps<{ portfolio: { portfolio_id: string; name: string; kind: 'real' | 'simulation'; archived: boolean } }>()
const emit = defineEmits<{ changed: []; deleted: [] }>()
type Panel = 'rename' | 'delete' | null
const open = ref(false)
const panel = ref<Panel>(null)
const name = ref('')
const typed = ref('')
const error = ref('')
const busy = ref(false)
const input = ref<HTMLInputElement>()
const url = () => `/portfolios/${props.portfolio.portfolio_id}`

async function show(p: Panel) {
  panel.value = p
  open.value = false
  error.value = ''
  name.value = props.portfolio.name
  typed.value = ''
  await nextTick()
  input.value?.focus()
}
function cancel() { panel.value = null; error.value = '' }
async function patch(body: Record<string, unknown>) {
  busy.value = true
  error.value = ''
  open.value = false
  try {
    await apiSend('PATCH', url(), body)
    panel.value = null
    emit('changed')
  } catch { error.value = 'saveFailed' }
  busy.value = false
}
async function remove() {
  busy.value = true
  error.value = ''
  try {
    await apiSend('DELETE', url())
    panel.value = null
    emit('deleted')
  } catch { error.value = 'deleteFailed' }
  busy.value = false
}
</script>

<template>
  <div
    class="actions-menu"
    data-testid="portfolio-actions"
  >
    <button
      type="button"
      aria-haspopup="true"
      :aria-expanded="open"
      data-testid="actions-toggle"
      @click="open = !open"
    >
      {{ $t('portfolio.actions.menu') }}
    </button>
    <ul
      v-if="open"
      class="menu"
      role="menu"
    >
      <li role="none">
        <button
          type="button"
          role="menuitem"
          data-testid="action-rename"
          @click="show('rename')"
        >
          {{ $t('portfolio.actions.rename') }}
        </button>
      </li>
      <li role="none">
        <button
          type="button"
          role="menuitem"
          data-testid="action-kind"
          @click="patch({ kind: portfolio.kind === 'real' ? 'simulation' : 'real' })"
        >
          {{ $t(portfolio.kind === 'real' ? 'portfolio.actions.markSimulation' : 'portfolio.actions.markReal') }}
        </button>
      </li>
      <li role="none">
        <button
          type="button"
          role="menuitem"
          data-testid="action-archive"
          @click="patch({ archived: !portfolio.archived })"
        >
          {{ $t(portfolio.archived ? 'portfolio.actions.restore' : 'portfolio.actions.archive') }}
        </button>
      </li>
      <li role="none">
        <button
          type="button"
          role="menuitem"
          data-testid="action-delete"
          @click="show('delete')"
        >
          {{ $t('portfolio.actions.delete') }}
        </button>
      </li>
    </ul>
    <form
      v-if="panel === 'rename'"
      class="panel"
      data-testid="rename-form"
      @submit.prevent="patch({ name })"
      @keydown.esc="cancel"
    >
      <label class="field">{{ $t('portfolio.actions.newName') }}<input
        ref="input"
        v-model.trim="name"
        required
        maxlength="80"
      ></label>
      <button
        class="primary"
        :disabled="busy || !name || name === portfolio.name"
      >
        {{ $t('portfolio.actions.save') }}
      </button>
      <button
        type="button"
        @click="cancel"
      >
        {{ $t('portfolio.actions.cancel') }}
      </button>
    </form>
    <form
      v-if="panel === 'delete'"
      class="panel"
      data-testid="delete-form"
      @submit.prevent="remove"
      @keydown.esc="cancel"
    >
      <p>{{ $t('portfolio.actions.deleteWarning', { name: portfolio.name }) }}</p>
      <label class="field">{{ $t('portfolio.actions.deleteType', { name: portfolio.name }) }}<input
        ref="input"
        v-model="typed"
        autocomplete="off"
        data-testid="delete-confirm-name"
      ></label>
      <button
        class="primary danger"
        data-testid="delete-confirm"
        :disabled="busy || typed !== portfolio.name"
      >
        {{ $t('portfolio.actions.deleteConfirm') }}
      </button>
      <button
        type="button"
        @click="cancel"
      >
        {{ $t('portfolio.actions.cancel') }}
      </button>
    </form>
    <p
      v-if="error"
      class="error"
      role="alert"
    >
      {{ $t(`portfolio.actions.${error}`) }}
    </p>
  </div>
</template>

<style scoped>
.actions-menu { position: relative; display: inline-block; max-width: 100%; }
.menu { position: absolute; z-index: 5; margin: var(--space-2) 0 0; padding: var(--space-2); list-style: none; background: var(--color-surface); border: 1px solid var(--color-border); border-radius: var(--radius-lg); min-width: 12rem; }
.menu button { display: block; width: 100%; text-align: left; }
.panel { display: block; margin-top: var(--space-3); padding: var(--space-3); border: 1px solid var(--color-border); border-radius: var(--radius-lg); max-width: 100%; }
.danger { border-color: var(--color-negative); }
</style>
