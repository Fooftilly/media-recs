import { test, expect } from 'vitest'
import { appendBatch } from './scrollWindow'
function batch(page, total = 101) {
  const first = (page - 1) * 24
  return {
    page,
    total,
    items: Array.from({ length: Math.min(24, total - first) }, (_, i) => first + i + 1),
    metadata_version: 1,
    overview_version: 1,
  }
}
test('the sliding window keeps a partial last batch and discards it on reverse', () => {
  const ui = { info: batch(1), batchSize: 24, page: 1, span: 1 }
  for (const [page, direction] of [
    [2, 1],
    [3, 1],
    [4, 1],
    [5, 1],
    [2, -1],
    [1, -1],
  ]) {
    ui.info = appendBatch(ui, batch(page), direction)
    ui.page = ui.info.page
    ui.span = Math.ceil(ui.info.items.length / 24)
    const first = direction === 1 ? Math.max(1, page - 2) : page
    const last = direction === 1 ? page : page + 2
    expect(ui.info.items).toEqual(
      Array.from({ length: last - first + 1 }, (_, i) => batch(first + i).items).flat(),
    )
    expect(ui.info.items.length).toBeLessThanOrEqual(72)
  }
})
test('do not splice across a reordering, deletion or changed snapshot', () => {
  const ui = { info: batch(1), batchSize: 24, page: 1, span: 1 }
  for (const changes of [
    { page: 1 },
    { total: 100 },
    { metadata_version: 2 },
    { overview_version: 3 },
  ]) {
    expect(appendBatch(ui, { ...batch(2), ...changes }, 1)).toBeNull()
  }
})
