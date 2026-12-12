import { createI18n } from 'vue-i18n'
import de from '@/locales/de.json'
import en from '@/locales/en.json'
import { apiGet, apiSend } from '@/api/client'

export const LANGUAGES = ['de', 'en'] as const
export type Language = (typeof LANGUAGES)[number]

export function createAppI18n(locale: Language = 'de') {
  return createI18n({
    legacy: false,
    locale,
    fallbackLocale: 'de',
    messages: { de, en },
  })
}
type AppI18n = ReturnType<typeof createAppI18n>
type LocaleRef = { value: string }

export function isLanguage(v: unknown): v is Language {
  return (LANGUAGES as readonly unknown[]).includes(v)
}

/** Apply a language to the running app (message catalogue, `<html lang>`). */
export function applyLanguage(locale: LocaleRef, lang: Language) {
  locale.value = lang
  document.documentElement.lang = lang
}

/** Load the stored language (backend settings store); `de` when it cannot be read. */
export async function initLanguage(i18n: AppI18n) {
  try {
    const { language } = await apiGet<{ language: unknown }>('/settings/language')
    if (isLanguage(language)) applyLanguage(i18n.global.locale, language)
  } catch {
    /* keep the default: the app must start without the setting */
  }
}

/** Persist the language, then switch. The UI stays unchanged if saving fails. */
export async function saveLanguage(locale: LocaleRef, lang: Language) {
  await apiSend('PUT', '/settings/language', { language: lang })
  applyLanguage(locale, lang)
}
