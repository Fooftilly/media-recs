import { mount, flushPromises } from '@vue/test-utils'
import { expect, test, vi } from 'vitest'
import WorkProgress from './components/WorkProgress.vue'
import { libraryKey } from './useLibrary'

const item = {
  id: 12,
  media_type: 'paper',
  edit_version: 7,
  progress: { unit: 'page', position: 9, total: null, edition: 'Print' },
}

function editor() {
  const ui = { run: (action) => action(), api: vi.fn().mockResolvedValue({ undo_id: 38 }) }
  const view = mount(WorkProgress, { props: { item }, global: { provide: { [libraryKey]: ui } } })
  const click = (name) =>
    view
      .findAll('button')
      .find((b) => b.text() === name)
      .trigger('click')
  return { ui, view, click }
}

test('refresh preserves the draft but cannot silently adopt a newer edit version', async () => {
  const { ui, view, click } = editor()
  await click('Update progress')
  await view.get('input').setValue('15')
  await view.setProps({
    item: { ...item, edit_version: 8, progress: { ...item.progress, position: 20 } },
  })
  expect(view.get('input').element.value).toBe('15')
  expect(view.text()).toContain('Page 20')
  await view.get('form').trigger('submit')
  expect(ui.api).not.toHaveBeenCalled()
  await click('Load saved progress')
  expect(view.get('input').element.value).toBe('20')
  await view.get('input').setValue('22')
  await view.get('form').trigger('submit')
  await flushPromises()
  expect(ui.api).toHaveBeenCalledWith('/items/12/progress', 'PUT', {
    media_type: 'paper',
    edit_version: 8,
    progress: { ...item.progress, position: 22 },
  })
  expect(ui.progressUndo.id).toBe(38)
  expect(view.find('form').exists()).toBe(false)
  view.unmount()
})

test('changing units drops the page total and leaves the saved progress intact on cancel', async () => {
  const { ui, view, click } = editor()
  await click('Update progress')
  await view.findAll('input')[1].setValue('70')
  await click('Percent')
  expect(view.findAll('input')).toHaveLength(1)
  expect(view.get('input').element.value).toBe('')
  await view.get('input').setValue('40')
  await click('Cancel')
  await click('Update progress')
  expect(view.findAll('input').map((n) => n.element.value)).toEqual(['9', ''])
  expect(ui.api).not.toHaveBeenCalled()
  view.unmount()
})

test('a late save keeps newer values and the original version until the owner reloads', async () => {
  const { ui, view, click } = editor()
  const pending = Promise.withResolvers()
  ui.api.mockReturnValueOnce(pending.promise)
  await click('Update progress')
  await view.get('input').setValue('10')
  await view.get('form').trigger('submit')
  await view.get('input').setValue('11')
  pending.resolve({ undo_id: 39 })
  await flushPromises()
  expect(ui.api.mock.calls[0][2].progress.position).toBe(10)
  expect(ui.progressUndo.id).toBe(39)
  expect(view.get('input').element.value).toBe('11')
  await view.setProps({
    item: { ...item, edit_version: 8, progress: { ...item.progress, position: 10 } },
  })
  expect(view.get('input').element.value).toBe('11')
  await view.get('form').trigger('submit')
  expect(ui.api).toHaveBeenCalledTimes(1)
  await click('Load saved progress')
  expect(view.get('input').element.value).toBe('10')
  view.unmount()
})

test('a late reset cannot close a reopened editor with identical values', async () => {
  const { ui, view, click } = editor()
  const pending = Promise.withResolvers()
  ui.api.mockReturnValueOnce(pending.promise)
  await click('Update progress')
  await click('Reset progress')
  await click('Cancel')
  await click('Update progress')
  pending.resolve({ undo_id: 40 })
  await flushPromises()
  expect(ui.api.mock.calls[0][2].progress).toBeNull()
  expect(view.get('input').element.value).toBe('9')
  view.unmount()
})

test('a conflict from an older save does not block a newer editor', async () => {
  const { ui, view, click } = editor()
  const pending = Promise.withResolvers()
  const report = vi.fn()
  ui.run = (action) => action().catch(report)
  ui.api.mockReturnValueOnce(pending.promise)
  await click('Update progress')
  await view.get('input').setValue('12')
  await view.get('form').trigger('submit')
  await view.setProps({
    item: { ...item, edit_version: 8, progress: { ...item.progress, position: 13 } },
  })
  await click('Load saved progress')
  await view.get('input').setValue('14')
  const conflict = Object.assign(new Error('Item changed'), { status: 409 })
  pending.reject(conflict)
  await flushPromises()
  expect(report).toHaveBeenCalledWith(conflict)
  expect(view.get('input').element.value).toBe('14')
  expect(view.text()).not.toContain('Refresh item')
  await view.get('form').trigger('submit')
  expect(ui.api.mock.calls[1][2].edit_version).toBe(8)
  view.unmount()
})

test('an incoming first position leaves the unsaved edition visible for review', async () => {
  const { view, click } = editor()
  await view.setProps({ item: { ...item, progress: null } })
  await click('Record progress')
  await view.get('input[type="text"]').setValue('Digital')
  await view.setProps({ item: { ...item, edit_version: 8 } })
  expect(view.text()).toContain('Print')
  expect(view.get('input[type="text"]').element.value).toBe('Digital')
  await click('Load saved progress')
  expect(view.find('input[type="text"]').exists()).toBe(false)
  view.unmount()
})
