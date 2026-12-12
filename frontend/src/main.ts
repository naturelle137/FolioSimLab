import { createApp } from 'vue'
import App from './App.vue'
import { createAppI18n } from './i18n'
import { createAppRouter } from './router'
import { apiGet } from './api/client'
import { initTheme, isThemeSetting, setThemeSetting, themeSetting } from './theme'
import './styles.css'

initTheme()
createApp(App).use(createAppI18n()).use(createAppRouter()).mount('#app')

// The backend copy wins (e.g. a fresh webview profile without localStorage).
apiGet<{ theme: string }>('/settings/theme')
  .then((r) => {
    if (isThemeSetting(r.theme) && r.theme !== themeSetting.value) setThemeSetting(r.theme)
  })
  .catch(() => undefined)
