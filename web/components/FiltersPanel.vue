<script setup>
import { useLibrary, options } from '../useLibrary'
import { toRefs, ref } from 'vue'
import ChoiceButtons from './ChoiceButtons.vue'
const ui = useLibrary()
const { filters } = toRefs(ui)
const names = {
  kind: 'Content',
  status: 'Status',
  source: 'Source',
  metadata_status: 'Metadata',
}
function setCaptions(value) {
  ui.filters.captions = value
  if (value === 'missing') ui.filters.transcript_text = ''
}
const name = ref('')
function save(kind) {
  const spec = Object.fromEntries(
    Object.entries({ ...ui.filters, query: ui.query, group_id: ui.group, sort: ui.sort }).filter(
      ([, value]) => value || value === 0,
    ),
  )
  if (ui.filter !== 'all') spec.rating = ui.filter === 'pending' ? 'unrated' : ui.filter
  ui.run(async () => {
    await ui.api('/views', 'POST', { name: name.value, kind, spec })
    name.value = ''
    ui.notice = 'Shortcut saved'
  })
}
function reset() {
  Object.assign(ui, {
    filters: { media_type: ui.filters.media_type },
    query: '',
    filter: 'all',
    group: null,
  })
}
</script>
<template>
  <h2>Filter library</h2>

  <ChoiceButtons
    v-for="(values, key) in options"
    :key="key"
    :label="names[key]"
    show-label
    :model-value="filters[key] || ''"
    @update:model-value="filters[key] = $event"
    :options="[{ id: '', label: 'All' }, ...values]"
  />
  <ChoiceButtons
    label="Date"
    show-label
    :model-value="filters.date_field || ''"
    :options="[{ id: '', label: 'Added' }, 'published']"
    @update:model-value="filters.date_field = $event"
  />
  <div class="grid">
    <label>Channel<input v-model.trim="filters.channel" /></label>
    <label>Tag<input v-model.trim="filters.tag" /></label>
    <label>All tags<input v-model="filters.tags_all" placeholder="Comma separated" /></label>
    <label>Any tag<input v-model="filters.tags_any" placeholder="Comma separated" /></label>
    <label>Exclude tags<input v-model="filters.tags_none" placeholder="Comma separated" /></label>
    <label
      >{{ filters.date_field === 'published' ? 'Published' : 'Added' }} from<input
        type="date"
        v-model="filters.since"
    /></label>
    <label
      >{{ filters.date_field === 'published' ? 'Published' : 'Added' }} through<input
        type="date"
        v-model="filters.until"
    /></label>
  </div>
  <ChoiceButtons
    label="Broadcast"
    show-label
    :model-value="filters.live_status || ''"
    :options="[
      { id: '', label: 'All' },
      { id: 'not_live', label: 'Regular videos' },
      { id: 'is_live', label: 'Live' },
      { id: 'is_upcoming', label: 'Upcoming' },
      { id: 'was_live', label: 'Replays' },
      { id: 'post_live', label: 'Processing' },
    ]"
    @update:model-value="filters.live_status = $event"
  />
  <ChoiceButtons
    label="Transcript"
    show-label
    :model-value="filters.captions || ''"
    :options="[{ id: '', label: 'All' }, 'saved', 'missing']"
    @update:model-value="setCaptions"
  />
  <div class="grid">
    <label
      >Min minutes<input type="number" min="1" max="1440" v-model="filters.min_minutes"
    /></label>
    <label
      >Max minutes<input type="number" min="1" max="1440" v-model="filters.max_minutes"
    /></label>
    <label
      >Language code<input v-model.trim="filters.language" maxlength="64" placeholder="en or en-GB"
    /></label>
    <label
      >Saved transcript contains<input
        v-model.trim="filters.transcript_text"
        maxlength="200"
        :disabled="filters.captions === 'missing'"
    /></label>
  </div>
  <p>
    Duration filters use the saved duration for any media, with or without a link. Broadcast and
    transcript filters require a YouTube link. Search reads saved captions only.
  </p>
  <div
    class="choices scroll-choices"
    v-if="ui.info.tags.length"
    role="group"
    aria-label="Saved tags"
  >
    <button
      v-for="tag in ui.info.tags
        .filter((t) => t.toLowerCase().includes((filters.tag || '').toLowerCase()))
        .slice(0, 40)"
      :key="tag"
      :aria-pressed="filters.tag === tag"
      @click="filters.tag = filters.tag === tag ? '' : tag"
    >
      {{ tag }}
    </button>
  </div>
  <div class="actions">
    <input v-model.trim="name" placeholder="Shortcut name" maxlength="80" /><button
      :disabled="!name"
      @click="save('search')"
    >
      Save search</button
    ><button :disabled="!name" @click="save('smart')">Save smart group</button
    ><button @click="reset">Reset filters</button>
  </div>
  <p>
    Shortcuts reopen these filters against the current library. Smart groups are dynamic and leave
    manual memberships unchanged.
  </p>
</template>
