// Only combine adjacent pages from the same library snapshot. Keep complete
// batches at the front, even when the final batch is short.
export function adjacentPage(ui, direction) {
  return direction < 0 ? ui.page - 1 : ui.page + ui.span
}

export function nextWindow(ui, direction) {
  const span = Math.min(ui.span + 1, 3)
  const page = direction < 0 ? ui.page - 1 : ui.page + ui.span + 1 - span
  return { page, span }
}

export function appendBatch(ui, incoming, direction) {
  const current = ui.info
  if (
    incoming.page !== adjacentPage(ui, direction) ||
    incoming.total !== current.total ||
    incoming.metadata_version !== current.metadata_version ||
    incoming.overview_version !== current.overview_version
  )
    return null
  const forward = direction > 0
  const { page, span } = nextWindow(ui, direction)
  const offset = (ui.span + 1 - span) * ui.batchSize
  const items = forward
    ? [...current.items.slice(offset), ...incoming.items]
    : [...incoming.items, ...current.items.slice(0, (span - 1) * ui.batchSize)]
  return { ...incoming, items, page }
}
