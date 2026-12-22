<script setup lang="ts">
import { computed } from 'vue'
import { activeTheme } from '@/theme'
import lockup from '@brand/foliosimlab-logo.svg'
import lockupOnDark from '@brand/foliosimlab-logo-on-dark.svg'
import mark from '@brand/foliosimlab-mark.svg'
import markOnDark from '@brand/foliosimlab-mark-on-dark.svg'

// `surface` is the background the logo sits on: `nav` (the header band, dark in every theme) or
// `page` (follows the active theme; decorative, the header already names the app). Variants come from assets/brand/.
const props = withDefaults(defineProps<{ kind?: 'lockup' | 'mark'; surface?: 'nav' | 'page' }>(), {
  kind: 'lockup',
  surface: 'page',
})
const dark = computed(() => props.surface === 'nav' || activeTheme.value === 'dark' || activeTheme.value === 'hc-dark')
const src = computed(() =>
  props.kind === 'mark' ? (dark.value ? markOnDark : mark) : dark.value ? lockupOnDark : lockup,
)
</script>

<template>
  <img
    class="brand-logo"
    :class="`brand-logo-${props.kind}`"
    :src="src"
    :alt="props.surface === 'nav' ? $t('app.logoAlt') : ''"
    data-testid="brand-logo"
  >
</template>

<style scoped>
.brand-logo {
  display: block;
  height: 2rem;
  width: auto;
  max-width: 100%;
  margin-bottom: var(--space-3);
}
.brand-logo-mark {
  height: 3rem;
}
</style>
