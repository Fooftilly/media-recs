import { request } from './api'

export const thumbnail = {
  mounted(el, { value }) {
    const controller = new AbortController()
    let loading = false
    const observer = new IntersectionObserver(async (entries) => {
      if (!entries.at(-1)?.isIntersecting || loading || controller.signal.aborted) return
      loading = true
      try {
        const blob = await request(
          sessionStorage.getItem('owner'),
          '/items/' + value + '/thumbnail',
          'GET',
          undefined,
          { signal: controller.signal, binary: true },
        )
        if (controller.signal.aborted) return
        if (blob) {
          el.src = URL.createObjectURL(blob)
          el.style.visibility = ''
        } else {
          el.hidden = true
        }
        observer.disconnect()
      } catch (error) {
        if (controller.signal.aborted) return
        if (error.status && error.status < 500) {
          el.hidden = true
          observer.disconnect()
        } else {
          // Keep the layout box observable. Retry only when it re-enters the viewport.
          el.style.visibility = 'hidden'
        }
      } finally {
        loading = false
      }
    })
    observer.observe(el)
    el.releaseThumbnail = () => {
      observer.disconnect()
      controller.abort()
      if (el.src) URL.revokeObjectURL(el.src)
    }
  },
  unmounted(el) {
    el.releaseThumbnail()
  },
}
