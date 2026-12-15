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
