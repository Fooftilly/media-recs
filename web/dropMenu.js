import { onBeforeUnmount, watch } from 'vue'

// Closing and placement for a details element whose last child floats over the page.
// Without floating content, for example in a grid card, the element stays a plain details.
export function useDropMenu(menu) {
  let listeners = null
  const panel = () => menu.value.lastElementChild
  const floats = () => getComputedStyle(panel()).position === 'absolute'

  function close(refocus) {
    if (!menu.value) return
    menu.value.open = false
    if (refocus) menu.value.querySelector('summary').focus()
  }
  // Keep the panel inside the window, wherever its button wraps to.
  function place() {
    const content = panel()
    content.style.translate = ''
    if (!floats()) return
    const edge = 8
    const { left, right } = content.getBoundingClientRect()
    const shift = Math.max(
      edge - left,
      Math.min(0, document.documentElement.clientWidth - edge - right),
    )
    if (shift) content.style.translate = shift + 'px'
  }
  // A dialog that the menu opened belongs to it, and focus returns to the menu afterwards.
  const outside = (target) =>
    target && !menu.value.contains(target) && !target.closest('dialog') && floats()

  function escape(event) {
    if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return
    if (!floats() || document.querySelector('dialog[open]')) return
    // One Escape closes only this menu. The page also uses it to clear a selection.
    event.preventDefault()
    close(true)
  }
  function stop() {
    listeners?.abort()
    listeners = null
  }
  function toggled() {
    stop()
    if (!menu.value?.open) return
    listeners = new AbortController()
    const { signal } = listeners
    place()
    window.addEventListener('resize', place, { signal })
    document.addEventListener('keydown', escape, { signal })
    document.addEventListener('pointerdown', (e) => outside(e.target) && close(), { signal })
    menu.value.addEventListener('focusout', (e) => outside(e.relatedTarget) && close(), { signal })
  }
  // The toggle event arrives late, after a quick key press or focus change. This does not.
  const observer = new MutationObserver(toggled)
  watch(menu, (element) => {
    stop()
    observer.disconnect()
    if (element) observer.observe(element, { attributeFilter: ['open'] })
  })
  onBeforeUnmount(() => {
    stop()
    observer.disconnect()
  })
  return { close }
}
