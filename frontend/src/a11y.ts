import { onUnmounted, watch, type Ref } from 'vue'

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'

/**
 * Modal dialog keyboard contract (WCAG 2.1.2, 2.4.3): Tab/Shift+Tab cycle inside `root`, Escape calls
 * `onEscape` (omit it for dialogs that must be answered), and focus returns to the opener on close.
 * Initial focus stays with the dialog component.
 */
export function useDialog(open: () => boolean, root: Ref<HTMLElement | null>, onEscape?: () => void) {
  let opener: HTMLElement | null = null
  const keydown = (e: KeyboardEvent) => {
    if (e.key === 'Escape' && onEscape) {
      e.preventDefault()
      onEscape()
      return
    }
    if (e.key !== 'Tab' || !root.value) return
    const items = [...root.value.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.offsetParent !== null || el === document.activeElement)
    if (!items.length) return
    const first = items[0]
    const last = items[items.length - 1]
    const active = document.activeElement
    if (!root.value.contains(active) || (e.shiftKey && (active === first || active === root.value.querySelector('[tabindex="-1"]')))) {
      e.preventDefault()
      ;(e.shiftKey ? last : first).focus()
    } else if (!e.shiftKey && active === last) {
      e.preventDefault()
      first.focus()
    }
  }
  const stop = watch(open, (now, was) => {
    if (now && !was) {
      opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
      document.addEventListener('keydown', keydown)
    } else if (!now && was) {
      document.removeEventListener('keydown', keydown)
      if (opener?.isConnected) opener.focus()
      opener = null
    }
  }, { flush: 'sync', immediate: true })
  onUnmounted(() => {
    stop()
    document.removeEventListener('keydown', keydown)
  })
}

/** Roving-tabindex arrow-key navigation for `role="tablist"` (WAI-ARIA APG): Left/Right/Home/End. */
export function tabKeydown(e: KeyboardEvent, names: readonly string[], current: string, select: (name: string) => void, idPrefix = 'tab-') {
  const i = names.indexOf(current)
  const next = { ArrowRight: (i + 1) % names.length, ArrowLeft: (i - 1 + names.length) % names.length, Home: 0, End: names.length - 1 }[e.key]
  if (next === undefined) return
  e.preventDefault()
  select(names[next])
  document.getElementById(`${idPrefix}${names[next]}`)?.focus()
}
