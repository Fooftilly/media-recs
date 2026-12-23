<script setup>
import { useLibrary, options, statusOptions, activeFilters } from '../useLibrary'
import { toRefs, ref, computed, reactive, watch } from 'vue'
import { creditLabel } from '../media'
import LanguageFilter from './LanguageFilter.vue'
import ChoiceButtons from './ChoiceButtons.vue'
const ui = useLibrary()
const { filters } = toRefs(ui)
const reasons = computed(() =>
  [
    ...new Set(
      [ui.info.feedback_options, ...Object.values(ui.info.media_feedback || {})].flatMap((group) =>
        Object.values(group || {}).flat(),
      ),
    ),
  ].sort(),
)
const advanced = { kind: 'Content', source: 'Source', metadata_status: 'Metadata' }
const activeAdvanced = computed(
  () =>
    [...Object.keys(advanced), 'live_status', 'captions', 'transcript_text'].filter(
      (key) => filters.value[key],
    ).length,
)
// On opening the panel reveal active constraints. Leave subsequent toggles to the owner.
const showAdvanced =
  !filters.value.media_type || filters.value.media_type === 'video' || !!activeAdvanced.value
const advancedSection = ref(null)
function showSourceFilters() {
  advancedSection.value.open = true
  advancedSection.value.querySelector('summary').focus()
}
defineExpose({ showSourceFilters })
function setCaptions(value) {
  ui.filters.captions = value
  if (value === 'missing') ui.filters.transcript_text = ''
}
const name = ref('')
function save(kind) {
  const spec = Object.fromEntries(
    Object.entries({
      ...activeFilters(ui.filters),
      query: ui.query,
      group_id: ui.group,
      sort: ui.sort,
      ...(ui.sort === 'Random' ? { seed: ui.seed } : {}),
    }).filter(([, value]) => value || value === 0),
  )
  if (ui.filter !== 'all') spec.rating = ui.filter === 'pending' ? 'unrated' : ui.filter
  ui.run(async () => {
    await ui.api('/views', 'POST', { name: name.value, kind, spec })
    name.value = ''
    ui.notice = 'Shortcut saved'
  })
}
// Keep an unfinished range beside its fields. Only a valid one reaches the filters.
const range = reactive({})
watch(
  () => [filters.value, filters.value.min_minutes, filters.value.max_minutes],
  ([, min, max]) => Object.assign(range, { min: min ?? '', max: max ?? '' }),
  { immediate: true, flush: 'sync' },
)
const rangeError = computed(() => {
  const { min, max } = range
  if ([min, max].some((v) => v !== '' && !(Number.isInteger(v) && v >= 1 && v <= 1440)))
    return 'Enter whole minutes from 1 to 1440.'
  return min !== '' && max !== '' && min > max ? 'Min minutes cannot exceed Max minutes.' : ''
})
function setRange(field, value) {
  range[field] = value === '' ? '' : Number(value)
  if (rangeError.value) return
  const { min, max } = range
  Object.assign(ui.filters, { min_minutes: min, max_minutes: max })
}
function reset() {
  Object.assign(ui, {
    filters: { media_type: ui.filters.media_type, continue_view: ui.filters.continue_view },
    query: '',
    filter: 'all',
    group: null,
  })
}
</script>
<template>
  <h2>Filter library</h2>
  <label
    ><input type="checkbox" v-model="ui.rememberSearch" />Remember search and text filters on reload
    in this tab</label
  >

  <label><input type="checkbox" v-model="filters.favorite" />Favorites only</label>
  <details class="advanced">
    <summary>
      Feedback reason{{ filters.feedback_reason ? ' · ' + filters.feedback_reason : '' }}
    </summary>
    <ChoiceButtons
      label="Feedback reason"
      :options="[{ id: '', label: 'All reasons' }, ...reasons]"
      :model-value="filters.feedback_reason || ''"
      @update:model-value="filters.feedback_reason = $event"
    />
  </details>
  <ChoiceButtons
    label="Status"
    show-label
    :model-value="filters.status || ''"
    @update:model-value="filters.status = $event"
    :options="[{ id: '', label: 'All' }, ...statusOptions(filters.media_type)]"
  />
  <ChoiceButtons
    v-if="filters.media_type === 'music' || (!filters.media_type && filters.music_unit)"
    label="Music unit"
    show-label
    :model-value="filters.music_unit || ''"
    @update:model-value="filters.music_unit = $event"
    :options="[{ id: '', label: 'All' }, 'track', 'album', 'release']"
  />
  <div class="grid">
    <label>{{ creditLabel(filters.media_type) }}<input v-model.trim="filters.channel" /></label>
    <label>Tag<input v-model.trim="filters.tag" /></label>
    <LanguageFilter v-model="filters.language" />
  </div>
  <ChoiceButtons
    label="Date"
    show-label
    :model-value="filters.date_field || ''"
    :options="[{ id: '', label: 'Added' }, 'published']"
    @update:model-value="filters.date_field = $event"
  />
  <div class="grid">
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
  <div class="grid">
    <label v-for="(label, field) in { min: 'Min minutes', max: 'Max minutes' }" :key="field"
      >{{ label
      }}<input
        type="number"
        min="1"
        max="1440"
        :value="range[field]"
        :aria-invalid="!!rangeError"
        :aria-describedby="rangeError ? 'range-error' : undefined"
        @input="setRange(field, $event.target.value)"
    /></label>
  </div>
  <p v-if="rangeError" id="range-error" class="blocked" aria-live="polite">{{ rangeError }}</p>
  <details ref="advancedSection" :open="showAdvanced" class="advanced">
    <summary>
      Advanced filters<span v-if="activeAdvanced"> · {{ activeAdvanced }} active</span>
    </summary>
    <ChoiceButtons
      v-for="(label, key) in advanced"
      :key="key"
      :label="label"
      show-label
      :model-value="filters[key] || ''"
      @update:model-value="filters[key] = $event"
      :options="[{ id: '', label: 'All' }, ...options[key]]"
    />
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
        >Saved transcript contains<input
          v-model.trim="filters.transcript_text"
          maxlength="200"
          :disabled="filters.captions === 'missing'"
      /></label>
    </div>
    <p>
      Broadcast and transcript filters require a YouTube link. Search reads saved captions only.
    </p>
  </details>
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
      :disabled="!name || !!rangeError"
      @click="save('search')"
    >
      Save search</button
    ><button :disabled="!name || !!rangeError" @click="save('smart')">Save smart group</button
    ><button @click="reset">Reset filters</button>
  </div>
  <p>
    Shortcuts reopen these filters against the current library. Smart groups are dynamic and leave
    manual memberships unchanged.
  </p>
</template>

<style scoped>
.advanced {
  margin-block: 16px;
}
summary {
  font-weight: 600;
  padding: 8px 0;
}
.advanced .choices {
  margin: 12px 0;
}
</style>
