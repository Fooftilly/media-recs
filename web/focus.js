// A write makes the page inert, so the browser drops focus. Put it back afterwards.
export function createFocusReturn() {
  let pending = null
  let opener = null

  const name = (element) => element.getAttribute('aria-label') || element.textContent.trim()

  function capture() {
    const target = document.activeElement
    // Keep an earlier target while a second refresh starts before focus could return.
    if (!target || target === document.body) return
    const source = target.closest('dialog') ? opener : target
    const card = source?.closest('article')
    pending = {
      target,
      source,
      label: source && name(source),
      card,
      item: card?.dataset.item,
      index: card ? [...card.parentElement.children].indexOf(card) : -1,
    }
  }

  const usable = (element) => element?.isConnected && !element.disabled

  function find({ target, source, label, card, item, index }) {
    if (usable(target) && !target.closest('dialog:not([open])')) return target
    if (usable(source)) return source
    if (!card) return null
    const current = item ? document.querySelector('article[data-item="' + item + '"]') : card
    if (!item && !card.isConnected) return null
    if (current)
      return (
        [...current.querySelectorAll('button,summary,input')].find(
          (control) => usable(control) && name(control) === label,
        ) || current.querySelector('a.title')
      )
    // The change moved this card out of the view. Continue at its former position.
    const cards = document.querySelectorAll('.feed > article[data-item]')
    return cards[Math.min(index, cards.length - 1)]?.querySelector('a.title')
  }

  function restore() {
    if (!pending) return
    const found = find(pending)
    const element = found || document.querySelector('main')
    if (!element || element.closest('[inert]')) return
    const moved = document.activeElement && document.activeElement !== document.body
    const { item } = pending
    const replaced = item && found && found.closest('article')?.dataset.item !== item
    pending = null
    if (moved) return
    element.focus({ preventScroll: true })
    // Follow focus only to another card. A reload must not move a page the owner scrolled.
    if (replaced) found.scrollIntoView?.({ block: 'nearest' })
  }

  return {
    capture,
    restore,
    // A dialog closes while the page behind it is inert and cannot return focus itself.
    opened: () => (opener = document.activeElement),
  }
}
