import { computed, reactive } from 'vue'

const STORAGE_KEY = 'foliosimlab.lab.enabled'
const USED_KEY = 'foliosimlab.lab.used'

/**
 * The "Labor" area (research, knowledge) stays out of the investor's way: it appears in the
 * navigation once switched on in Settings or once it has been opened (the choice is remembered).
 */
export const lab = reactive({
  enabled: read(STORAGE_KEY),
  used: read(USED_KEY),
})
export const labVisible = computed(() => lab.enabled || lab.used)
export const LAB_SECTIONS = ['research', 'knowledge'] as const

function read(key: string): boolean {
  try {
    return localStorage.getItem(key) === '1'
  } catch {
    return false
  }
}

export function setLabEnabled(on: boolean) {
  lab.enabled = on
  try {
    localStorage.setItem(STORAGE_KEY, on ? '1' : '0')
  } catch {
    /* in-memory state still drives this session */
  }
}

/** Opening a lab page counts as using the lab: the entry stays in the navigation afterwards. */
export function markLabUsed() {
  if (lab.used) return
  lab.used = true
  try {
    localStorage.setItem(USED_KEY, '1')
  } catch {
    /* in-memory state still drives this session */
  }
}
