import { expect, test } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import EpisodeTracker from './components/EpisodeTracker.vue'
import { libraryKey } from './useLibrary'
import { catalog, progress } from './episodeProgress'

const screen = {
  provider: 'TMDB',
  source_id: '10',
  seasons: [
    { number: 2, count: 4 },
    { number: 0, count: 2 },
    { number: 1, count: 3 },
  ],
  watched_episodes: [
    [1, 1],
    [1, 3],
    [2, 4],
  ],
}
const dated = (number, air_date = '2020-01-01') => ({ number, air_date })

test('next crosses season boundaries without specials and preview only adds unwatched pairs', () => {
  const state = progress(screen, new Map())
  expect(state.next).toEqual({ season: 1, episode: 2, estimated: true, partial: false })
  expect(state.preview(2, 2, true)).toMatchObject({
    pairs: [
      [1, 2],
      [2, 1],
      [2, 2],
    ],
    confirmNumbers: true,
    ranges: [
      { season: 1, start: 2, end: 2 },
      { season: 2, start: 1, end: 2 },
    ],
  })
  expect(state.preview(2, null, false).pairs).toEqual([
    [2, 1],
    [2, 2],
    [2, 3],
  ])
  expect(state.preview(0, null, false).pairs).toEqual([
    [0, 1],
    [0, 2],
  ])
  const complete = { ...screen, watched_episodes: [...screen.watched_episodes, [1, 2]] }
  expect(progress(complete, new Map()).next).toMatchObject({ season: 2, episode: 1 })
})

test('loaded seasons never fill gaps, ambiguous numbers or unknown air dates from totals', () => {
  const rows = catalog([
    dated(9),
    dated(1),
    dated(1),
    dated(1),
    dated(0),
    dated(null),
    dated(3, ''),
    dated(4, '2022-02-30'),
    dated(5, '2025-01-01'),
    dated(6, '2025-02-01'),
    dated(7),
  ])
  const state = progress(
    { seasons: [{ number: 1, count: 10 }] },
    new Map([[1, rows]]),
    '2025-01-01',
  )
  expect(state.next).toEqual({ season: 1, episode: 7, partial: true, estimated: false })
  expect(state.preview(1, null, false)).toMatchObject({
    pairs: [
      [1, 7],
      [1, 9],
    ],
    partial: true,
    confirmNumbers: false,
  })
  expect(state.preview(1, 7, false).pairs).toEqual([[1, 7]])
  expect(state.preview(1, 2, false).error).toMatch(/listed/)
  expect(state.preview(1, 6, false).error).toMatch(/No new/)
  expect(
    progress(
      screen,
      new Map([
        [1, []],
        [2, []],
      ]),
    ).next,
  ).toBeNull()
})

test('missing seasons prevent automatic crossing and unknown numbers need confirmation', () => {
  const state = progress({ seasons: [{ number: 2, count: 2 }] }, new Map())
  expect(state.next).toMatchObject({ season: 2, partial: true })
  expect(state.preview(2, 1, true).error).toMatch(/Missing/)
  expect(state.preview(2, 3, false).error).toMatch(/exceeds/)
  expect(state.preview(1, 2, false)).toMatchObject({
    pairs: [
      [1, 1],
      [1, 2],
    ],
    confirmNumbers: true,
  })
  expect(state.preview(3, 99999, false).error).toMatch(/limit/)
})

test('discard previews and late provider results after a version or series change', async () => {
  let finish
  const api = () =>
    new Promise((resolve) => {
      finish = resolve
    })
  const item = { id: 1, edit_version: 0, screen }
  const tracker = mount(EpisodeTracker, {
    props: { item },
    global: { provide: { [libraryKey]: { api } } },
  })
  const click = (label) =>
    tracker
      .findAll('button')
      .find((b) => b.text().includes(label))
      .trigger('click')
  await click('Preview season')
  expect(tracker.text()).toContain('Cancel preview')
  await tracker.setProps({ item: { ...item, edit_version: 1 } })
  expect(tracker.text()).not.toContain('Cancel preview')
  await click('Load episode titles')
  await tracker.setProps({
    item: { ...item, edit_version: 2, screen: { ...screen, source_id: '11' } },
  })
  finish([{ ...dated(2), name: 'Old series' }])
  await flushPromises()
  expect(tracker.text()).not.toContain('Old series')
  await click('Preview season')
  expect(tracker.text()).toContain('I confirm')
  tracker.unmount()
})
