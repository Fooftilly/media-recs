import { createApp } from 'vue'
import App from './App.vue'
import './theme'
import './style.css'
import './feed.css'
import './selection.css'
import './metadata.css'
import { libraryRouter } from './router'
const router = libraryRouter()
const app = createApp(App).use(router)
router.isReady().then(() => app.mount('#app'))
