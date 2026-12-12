import { createApp } from 'vue'
import App from './App.vue'
import { createAppI18n, initLanguage } from './i18n'
import { createAppRouter } from './router'
import { apiGet } from './api/client'
import { initTheme, isThemeSetting, setThemeSetting, themeSetting } from './theme'
import './styles.css'

initTheme()
const i18n = createAppI18n()
// Load the stored language before mounting: no flash of the wrong language.
void initLanguage(i18n).then(() => createApp(App).use(i18n).use(createAppRouter()).mount('#app'))

// The backend copy wins (e.g. a fresh webview profile without localStorage).
apiGet<{ theme: string }>('/settings/theme')
  .then((r) => {
    if (isThemeSetting(r.theme) && r.theme !== themeSetting.value) setThemeSetting(r.theme)
  })
  .catch(() => undefined)
