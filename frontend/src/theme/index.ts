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
