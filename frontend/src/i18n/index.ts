import { createI18n } from 'vue-i18n'
import de from '@/locales/de.json'
import en from '@/locales/en.json'

// `de` is the only shipped locale in v0.1.x; `en` is prepared (empty) and the
// locale switch is intentionally not exposed in the UI yet (v0.9.0).
export function createAppI18n() {
  return createI18n({
    legacy: false,
    locale: 'de',
    fallbackLocale: 'de',
    messages: { de, en },
  })
}
