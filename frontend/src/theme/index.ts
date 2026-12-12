import { apiGet, apiSend } from '@/api/client'
import './light.css'
import './dark.css'
import './hc-light.css'
import './hc-dark.css'

export const THEMES = ['light', 'dark', 'hc-light', 'hc-dark'] as const
export type ThemeName = (typeof THEMES)[number]

/** Sets the `data-theme` attribute on `<html>`. MVP ships `light` only. */
export function applyTheme(name: ThemeName, root: HTMLElement = document.documentElement): void {
  root.setAttribute('data-theme', name)
}

export function isTheme(v: unknown): v is ThemeName {
  return (THEMES as readonly unknown[]).includes(v)
}

/** Apply the stored theme (backend settings store); `light` when it cannot be read. */
export async function initTheme(): Promise<void> {
  try {
    const { theme } = await apiGet<{ theme: unknown }>('/settings/theme')
    if (isTheme(theme)) applyTheme(theme)
  } catch {
    /* keep light: the app must start without the setting */
  }
}

/** Persist the theme, then apply it. The UI stays unchanged if saving fails. */
export async function saveTheme(name: ThemeName): Promise<void> {
  await apiSend('PUT', '/settings/theme', { theme: name })
  applyTheme(name)
}
