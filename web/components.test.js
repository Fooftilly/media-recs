import { expect, test, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import EditorDialog from './components/EditorDialog.vue'
import MetadataQueue from './components/MetadataQueue.vue'
import RatingControls from './components/RatingControls.vue'
import { libraryKey } from './useLibrary'
import { thumbnail } from './thumbnail'

function render(component, ui, props = {}) {
  return mount(component, { props, global: { provide: { [libraryKey]: ui } } })
}
afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  sessionStorage.clear()
})
test('a pending save owns the dialog until completion', async () => {
  let finish
  const ui = reactive({
    info: { groups: [] },
    run: (fn) => fn(),
    api: () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  })
  const wrapper = render(EditorDialog, ui)
  const dialog = wrapper.get('dialog').element
  dialog.showModal = vi.fn()
  dialog.close = vi.fn()
  wrapper.vm.show('comment', { id: 1, metadata: {} })
  await nextTick()
  await wrapper.get('textarea').setValue('Practical examples')
  await wrapper.get('form').trigger('submit')
  wrapper.vm.show('topic')
  expect(wrapper.get('textarea').element.value).toBe('Practical examples')
  expect(wrapper.get('fieldset').element.disabled).toBe(true)
  expect(dialog.close).not.toHaveBeenCalled()
  finish()
  await flushPromises()
  expect(dialog.close).toHaveBeenCalledOnce()
  expect(wrapper.get('fieldset').element.disabled).toBe(false)
})
test('metadata form sends only changed settings', async () => {
  const settings = { days: 7, retry_hours: 24, automatic: false }
  const ui = reactive({
    settings: { ...settings, retry_hours: 8 },
    info: { settings, stats: { total: 0 }, queue: {} },
    api: vi.fn(),
    run: (fn) => fn(),
  })
  await render(MetadataQueue, ui).get('form').trigger('submit')
  expect(ui.api).toHaveBeenCalledWith('/settings', 'PATCH', { retry_hours: 8 })
})
test('clicking an active rating clears it with the displayed version', async () => {
  const ui = reactive({ run: (fn) => fn(), api: vi.fn() })
  const w = render(RatingControls, ui, { item: { id: 4, rating: 'like', edit_version: 9 } })
  await w.get('.like').trigger('click')
  expect(ui.api).toHaveBeenCalledWith('/items/4', 'PATCH', { rating: null, edit_version: 9 })
})
test('idle tab lazy-loads through the authenticated owner endpoint after a pause', async () => {
  sessionStorage.setItem('owner', 'owner')
  let visible
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        visible = cb
      }
      observe() {}
      disconnect() {}
    },
  )
  const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }))
  vi.stubGlobal('fetch', fetch)
  const el = document.createElement('img')
  thumbnail.mounted(el, { value: 7 })
  expect(fetch).not.toHaveBeenCalled()
  await visible([{ isIntersecting: true }])
  expect(fetch).toHaveBeenCalledWith(
    '/items/7/thumbnail',
    expect.objectContaining({
      headers: expect.objectContaining({ Authorization: 'Bearer owner' }),
    }),
  )
  expect(el.hidden).toBe(true)
  expect(el.src).toBe('')
  thumbnail.unmounted(el)
})
