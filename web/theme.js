import { ref, watch } from 'vue'

const key = 'yt-recs-theme'
const saved = localStorage.getItem(key)

// An empty choice follows the system. The styles read the attribute through color-scheme.
export const theme = ref(['light', 'dark'].includes(saved) ? saved : '')
watch(
  theme,
  (value) => {
    if (value) {
      localStorage.setItem(key, value)
      document.documentElement.dataset.theme = value
    } else {
      localStorage.removeItem(key)
      delete document.documentElement.dataset.theme
    }
  },
  { immediate: true, flush: 'sync' },
)
