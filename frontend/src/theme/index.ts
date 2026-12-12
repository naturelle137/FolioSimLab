import { ref } from 'vue'
import { apiSend } from '@/api/client'
import './light.css'
import './dark.css'
import './hc-light.css'
import './hc-dark.css'

export const THEMES = ['light', 'dark', 'hc-light', 'hc-dark'] as const
export type ThemeName = (typeof THEMES)[number]
export const THEME_SETTINGS = ['system', ...THEMES] as const
export type ThemeSetting = (typeof THEME_SETTINGS)[number]

const STORAGE_KEY = 'foliosimlab.theme'

/** The user's choice (`system` follows the OS) and the theme actually applied. */
export const themeSetting = ref<ThemeSetting>('system')
export const activeTheme = ref<ThemeName>('light')

export function isThemeSetting(v: unknown): v is ThemeSetting {
  return typeof v === 'string' && (THEME_SETTINGS as readonly string[]).includes(v)
}

/** Maps a setting to a concrete theme; `system` reads `prefers-color-scheme` / `prefers-contrast: more`. */
export function resolveTheme(setting: ThemeSetting, prefersDark: boolean, prefersMore: boolean): ThemeName {
  if (setting !== 'system') return setting
  return `${prefersMore ? 'hc-' : ''}${prefersDark ? 'dark' : 'light'}` as ThemeName
}

/** Sets the `data-theme` attribute on `<html>` and publishes the active theme (charts redraw on it). */
export function applyTheme(name: ThemeName, root: HTMLElement = document.documentElement): void {
  root.setAttribute('data-theme', name)
  if (root === document.documentElement) activeTheme.value = name
}

const query = (q: string) => (typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(q) : null)

function refresh(): void {
  applyTheme(
    resolveTheme(themeSetting.value, !!query('(prefers-color-scheme: dark)')?.matches, !!query('(prefers-contrast: more)')?.matches),
  )
}

/** Sets and applies the setting; the choice is mirrored to localStorage so the next start has no flash. */
export function setThemeSetting(setting: ThemeSetting): void {
  themeSetting.value = setting
  try {
    localStorage.setItem(STORAGE_KEY, setting)
  } catch {
    /* storage unavailable: the backend copy still persists the choice */
  }
  refresh()
}

/** Applies the stored choice (default `system`) and follows OS changes live. */
export function initTheme(): void {
  let stored: unknown = null
  try {
    stored = localStorage.getItem(STORAGE_KEY)
  } catch {
    /* ignore */
  }
  themeSetting.value = isThemeSetting(stored) ? stored : 'system'
  refresh()
  for (const q of ['(prefers-color-scheme: dark)', '(prefers-contrast: more)']) query(q)?.addEventListener('change', refresh)
}

/** ECharts base option read from the active theme tokens (text, axes, grid lines, tooltip). Call at draw time; apply with `setOption` before the series option. */
export function chartBase(): Record<string, unknown> {
  const css = getComputedStyle(document.documentElement)
  const v = (name: string) => css.getPropertyValue(name).trim()
  const axis = {
    axisLine: { lineStyle: { color: v('--color-border') } },
    axisTick: { lineStyle: { color: v('--color-border') } },
    axisLabel: { color: v('--color-text-muted') },
    nameTextStyle: { color: v('--color-text-muted') },
    splitLine: { lineStyle: { color: v('--color-border'), opacity: 0.5 } },
  }
  return {
    backgroundColor: 'transparent',
    textStyle: { color: v('--color-text'), fontFamily: v('--font-family') },
    legend: { textStyle: { color: v('--color-text') } },
    tooltip: {
      backgroundColor: v('--color-surface'),
      borderColor: v('--color-border'),
      textStyle: { color: v('--color-text') },
    },
    xAxis: axis,
    yAxis: axis,
  }
}

export function isTheme(v: unknown): v is ThemeName {
  return (THEMES as readonly unknown[]).includes(v)
}

/** Persist a concrete theme (onboarding), then apply it. The UI stays unchanged if saving fails. */
export async function saveTheme(name: ThemeName): Promise<void> {
  await apiSend('PUT', '/settings/theme', { theme: name })
  setThemeSetting(name)
}
