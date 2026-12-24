// A browser opens six connections to the app. Slow page previews must not fill them all.
const maxPreviews = 3
let previews = 0
const waiting = new Set()
function previewSlot(signal) {
  if (previews < maxPreviews) {
    previews++
    return Promise.resolve()
  }
  return new Promise((resolve, reject) => {
    waiting.add(resolve)
    signal.addEventListener('abort', () => {
      if (waiting.delete(resolve)) reject(signal.reason)
    })
  })
}
function freePreviewSlot() {
  const [next] = waiting
  if (!next) return previews--
  waiting.delete(next)
  next()
}

export const thumbnail = {
  mounted(el, { value: { id, api, preview } }) {
    const controller = new AbortController()
    let loading = false
    const observer = new IntersectionObserver(async (entries) => {
      if (!entries.at(-1)?.isIntersecting || loading || controller.signal.aborted) return
      loading = true
      let slot = false
      try {
        if (preview) {
          await previewSlot(controller.signal)
          slot = true
        }
        const blob = await api('/items/' + id + '/thumbnail', 'GET', undefined, {
          signal: controller.signal,
          binary: true,
        })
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
        if (slot) freePreviewSlot()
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
