import { createApp } from 'vue'
import App from './App.vue'
import { createAppI18n, initLanguage } from './i18n'
import { createAppRouter } from './router'
import { applyTheme, initTheme } from './theme'
import './styles.css'

applyTheme('light')
const i18n = createAppI18n()
// Load the stored language before mounting: no flash of the wrong language.
void Promise.all([initLanguage(i18n), initTheme()]).then(() => createApp(App).use(i18n).use(createAppRouter()).mount('#app'))
