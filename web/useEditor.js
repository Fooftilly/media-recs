import { computed, watch, nextTick, reactive, toRefs } from 'vue'

export function useEditor(ui, dialog) {
  const form = reactive({
    screen: null,
    identity: null,
    generation: 0,
    mode: '',
    selected: null,
    comment: '',
    feedback: [],
    tagText: '',
    title: '',
    mediaType: '',
    creator: '',
    year: '',
    name: '',
    raw: '',
    rating: null,
    target: null,
    language: 'en',
    fixes: {},
    transcript: '',
    possible: [],
    saving: false,
  })
  const tags = computed(() =>
    form.tagText
      .split(',')
      .map((tag) => tag.trim())
      .filter(Boolean),
  )
  const urls = computed(() =>
    form.raw
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean),
  )

  // Track automatic values for the entire draft, even when the lookup remounts.
  const filled = new Map()
  let originalIdentity
  let original
  let added = []
  function chooseMatch(match) {
    form.screen = match
    const credit = form.mediaType === 'tv_show' ? match?.created_by : match?.director
    for (const [field, value] of [
      ['title', match?.title],
      ['year', match?.year],
      ['creator', credit?.length <= 200 ? credit : null],
    ]) {
      const autoFilled = filled.has(field) && form[field] === filled.get(field)
      filled.delete(field)
      if (autoFilled || !String(form[field] || '').trim()) {
        form[field] = value || ''
        if (value) filled.set(field, value)
      }
    }
  }
  watch([() => form.mediaType, () => urls.value.length > 1], () => chooseMatch(null), {
    flush: 'sync',
  })
  // A reviewed match only covers the work it was shown for.
  watch(
    () => [form.title, form.mediaType, form.raw],
    () => {
      form.possible = []
    },
    { flush: 'sync' },
  )
  // Everything the owner can type or choose. Loaded text and dialog state do not count.
  function draft() {
    const fields = 'comment feedback tagText title mediaType creator year name raw rating target'
    return JSON.stringify([
      ...fields.split(' ').map((field) => form[field]),
      form.fixes,
      form.identity,
      form.screen,
    ])
  }
  const changed = () => draft() !== original
  function show(mode, item = null, text = '') {
    if (form.saving) return
    filled.clear()
    form.generation++
    form.transcript = text
    form.selected = item
    form.identity = {
      unit: 'work',
      ...item?.identity,
      sources: (item?.identity?.sources || []).map((source) => ({ ...source })),
    }
    originalIdentity = JSON.stringify(form.identity)
    form.comment = item?.user_comment || ''
    form.feedback = [...(item?.feedback || [])]
    form.tagText = ''
    form.mode = mode
    form.name = form.raw = form.title = ui.error = ''
    form.mediaType = item?.media_type || ui.filters?.media_type || ''
    if (form.mediaType === 'reading') form.mediaType = ''
    form.screen = item?.screen || null
    form.creator = item?.creator || ''
    form.year = item?.release_year || ''
    form.fixes = {}
    form.possible = []
    if (mode === 'edit') {
      form.title = item.title
      form.fixes = { ...item.corrections }
    }
    if (mode === 'rename') form.name = item.name
    form.rating = null
    form.target = ui.topic?.id ?? null
    original = draft()
    nextTick(() => {
      if (!dialog.value) return
      dialog.value.showModal()
      dialog.value.scrollTop = 0
      dialog.value.querySelector('input,textarea')?.focus({ preventScroll: true })
    })
  }
  // Saving beside a possible duplicate is a separate choice. The normal submit only checks
  // again, so a double click or a second Enter cannot accept an unread warning.
  async function submit({ separate = false } = {}) {
    if (form.saving || ui.writing) {
      ui.error = 'Save already in progress.'
      return
    }
    const previous = form.selected?.screen
    const discardProgress =
      form.mode === 'edit' &&
      previous?.watched_episodes?.length &&
      (previous.provider !== form.screen?.provider ||
        previous.source_id !== form.screen?.source_id ||
        previous.tmdb_type !== form.screen?.tmdb_type)
    if (
      discardProgress &&
      !confirm('This will erase watched episodes for the previous match. Continue?')
    )
      return
    form.saving = true
    added = []
    await ui.run(async () => {
      const media = {
        ...(urls.value.length <= 1 && JSON.stringify(form.identity) !== originalIdentity
          ? { identity: form.identity }
          : {}),
        ...(form.screen || form.selected?.screen ? { screen: form.screen } : {}),
        media_type: form.mediaType || null,
        creator: form.creator,
        release_year: form.year || null,
      }
      if (form.mode === 'edit') {
        const corrections = Object.fromEntries(
          Object.entries(form.fixes).filter(([, v]) => v !== '' && v != null),
        )
        await ui.api('/items/' + form.selected.id + '/details', 'PUT', {
          title: form.title,
          corrections,
          ...(discardProgress ? { discard_progress: true } : {}),
          ...media,
          edit_version: form.selected.edit_version,
        })
        ui.notice = 'Details saved'
      } else if (form.mode === 'transcript') {
        await ui.api(
          '/items/' +
            form.selected.id +
            '/transcript?language=' +
            encodeURIComponent(form.language),
          'POST',
        )
        ui.notice = 'Transcript saved. Open Transcript to read it.'
      } else if (form.mode === 'rename') {
        await ui.api('/groups/' + form.selected.id, 'PUT', {
          name: form.name,
          previous: form.selected.name,
        })
      } else if (form.mode === 'links') {
        const result = await ui.api('/items', 'POST', {
          urls: urls.value,
          ...media,
          ...(urls.value.length > 1 ? { creator: '', release_year: null } : {}),
          title: form.title,
          tags: tags.value,
          rating: form.rating,
          group_id: form.target,
          // An empty list asks for the check. Without the list, links are saved unchecked.
          ...(urls.value.length > 1
            ? {}
            : { separate_from: separate ? form.possible.map((row) => row.id) : [] }),
        })
        if (result[0]?.possible) {
          form.possible = result[0].possible
          return
        }
        added = result.filter((r) => r.inserted).map((r) => r.id)
        ui.notice = added.length + ' added · ' + (result.length - added.length) + ' already saved'
        ui.page = 1
      } else if (form.mode === 'comment') {
        await ui.api('/items/' + form.selected.id + '/comment', 'PUT', {
          edit_version: form.selected.edit_version,
          user_comment: form.comment,
          feedback: [...form.feedback],
        })
        ui.notice = form.comment.trim()
          ? 'Comment saved'
          : form.feedback.length
            ? 'Feedback saved'
            : 'Feedback removed'
      } else if (form.mode === 'tags') {
        await ui.api('/items/' + form.selected.id + '/tags', 'POST', { tags: tags.value })
        ui.notice = 'Tags saved'
      } else {
        const group = await ui.api('/groups', 'POST', { name: form.name })
        ui.notice = 'Group ready · ' + group.name
      }
      dialog.value.close()
    })
    form.saving = false
    if (added.length) await ui.reportHidden?.(added)
  }
  return { ...toRefs(form), tags, urls, submit, show, chooseMatch, changed }
}
