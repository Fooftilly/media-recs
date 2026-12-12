import { request } from './api'
export const thumbnail = {
  mounted(el, { value }) {
    const controller = new AbortController()
    const observer = new IntersectionObserver(async (entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return
      observer.disconnect()
      try {
        const blob = await request(
          sessionStorage.getItem('owner'),
          '/items/' + value + '/thumbnail',
          'GET',
          undefined,
          { signal: controller.signal, binary: true },
        )
        if (!blob) {
          el.hidden = true
          return
        }
        if (!controller.signal.aborted) el.src = URL.createObjectURL(blob)
      } catch {
        el.hidden = true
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
