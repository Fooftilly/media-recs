<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef } from 'vue'
import { useLibrary } from '../useLibrary'
import { mediaLabels } from '../media'
import ChoiceButtons from './ChoiceButtons.vue'

const props = defineProps({
  source: { type: Object, required: true },
  api: { type: Function, required: true },
})
const emit = defineEmits(['cancel', 'done'])
const ui = useLibrary()
const fields = {
  url: 'URL',
  youtube_id: 'YouTube video ID',
  title: 'Title',
  creator: 'Creator',
  release_year: 'Year',
  media_type: 'Media type',
  rating: 'Rating',
  status: 'Status',
  tags: 'Tags',
  user_comment: 'Comment',
  unit: 'Unit',
  edition: 'Edition or version',
  isbn: 'ISBN',
  doi: 'DOI',
  openlibrary_work: 'Open Library work',
  openlibrary_edition: 'Open Library edition',
}
const options = {
  media_type: Object.keys(mediaLabels).filter((k) => k !== 'reading'),
  rating: ['unrated', 'like', 'neutral', 'dislike'],
  status: ['pending', 'in_progress', 'watched', 'dismissed'],
}
const states = {
  new: 'New',
  known: 'Known',
  possible: 'Possible duplicate',
  invalid: 'Invalid',
  conflict: 'Conflict',
}
const config = reactive({ columns: {}, scales: {}, edits: {}, excluded: [] })
const report = shallowRef(null),
  selected = ref(new Set()),
  dirty = ref(false),
  busy = ref(false),
  failure = ref(''),
  filter = ref('all'),
  page = ref(0)
const controller = new AbortController()
onUnmounted(() => controller.abort())
const likes = props.source.mode === 'likes'
const rows = computed(() => report.value?.rows || [])
const filters = computed(() => [
  { id: 'all', label: 'All · ' + rows.value.length },
  ...Object.entries(states).map(([id, text]) => ({
    id,
    label: text + ' · ' + (report.value.counts[id] || 0),
  })),
])
const filtered = computed(() =>
  rows.value.filter((r) => filter.value === 'all' || r.state === filter.value),
)
const perPage = 15
const visible = computed(() =>
  filtered.value.slice(page.value * perPage, (page.value + 1) * perPage),
)
const scaleValues = computed(() => {
  const result = []
  for (const [key, list] of Object.entries(options)) {
    if (likes && key === 'rating') continue
    const values = new Set(rows.value.map((r) => r.raw[key]).filter((v) => v && v.length <= 128))
    for (const value of [...values].slice(0, 100)) result.push({ key, value, list })
  }
  return result
})
function label(value) {
  return mediaLabels[value] || value.replaceAll('_', ' ')
}
function column(key, value) {
  config.columns[key] = value
  delete config.scales[key]
  dirty.value = true
}
function update(kind, key, name, value) {
  config[kind][key] = { ...config[kind][key], [name]: value }
  if (kind === 'scales' && !value) delete config[kind][key][name]
  dirty.value = true
}
function exclude(n) {
  const omitted = config.excluded
  if (omitted.includes(n)) omitted.splice(omitted.indexOf(n), 1)
  else omitted.push(n)
  selected.value.delete(n)
  dirty.value = true
}
function defaults() {
  selected.value = new Set(rows.value.filter((r) => r.checked).map((r) => r.number))
}
function body() {
  return { ...props.source, ...config }
}
async function check() {
  if (busy.value) return
  busy.value = true
  ui.error = ''
  failure.value = ''
  try {
    const next = await props.api('/import/review', 'POST', body(), {
      standalone: true,
      signal: controller.signal,
    })
    const previous = report.value
    report.value = next
    // Keep deliberate exclusions. Never carry consent across a changed match.
    const choices = new Set()
    for (const r of next.rows) {
      const old = previous?.rows[r.number - 1]
      const same =
        old?.allowed &&
        old.state === r.state &&
        old.message === r.message &&
        old.version === r.version &&
        JSON.stringify(old.fields) === JSON.stringify(r.fields)
      if (
        r.allowed &&
        (same
          ? selected.value.has(r.number)
          : r.checked && (!old?.allowed || selected.value.has(r.number)))
      )
        choices.add(r.number)
    }
    selected.value = choices
    filter.value = 'all'
    page.value = 0
    dirty.value = false
  } catch (e) {
    if (!controller.signal.aborted) {
      failure.value = e.message
      dirty.value = true
    }
  } finally {
    busy.value = false
  }
}
function commit() {
  if (!selected.value.size || busy.value || dirty.value || ui.writing) return
  const selection = { source: body(), selected: [...selected.value], review: report.value.review }
  ui.run(async () => {
    try {
      const result = await props.api('/import/commit', 'POST', selection)
      ui.notice = result.added + ' added · ' + result.existing + (likes ? ' rated' : ' existing')
      emit('done', result)
    } catch (error) {
      dirty.value = true
      throw error
    }
  })
}
onMounted(check)
</script>
<template>
  <fieldset class="review" :disabled="busy || ui.writing">
    <h3>Review import</h3>
    <p v-if="busy" role="status">Checking rows…</p>
    <p role="alert" v-if="failure">{{ failure }}</p>
    <template v-if="report">
      <p v-if="report.group">New items will join {{ report.group }}.</p>
      <p v-if="likes">
        Selected YouTube videos will be rated Like. Review existing ratings before selecting a
        change.
      </p>
      <p v-else>
        Existing items stay unchanged. Select a possible duplicate only to save a separate item.
      </p>
      <details v-if="report.headers.length">
        <summary>Map CSV columns</summary>
        <div class="mapping">
          <label v-for="(name, key) in fields" :key="key"
            >{{ name }}
            <select
              :value="config.columns[key] ?? report.columns[key]"
              @change="column(key, $event.target.value)"
            >
              <option value="">Ignore</option>
              <option v-for="col in report.headers" :key="col" :value="col">{{ col }}</option>
            </select></label
          >
        </div>
        <p>
          Recheck after changing columns to see their values. A YouTube Video ID supplies a missing
          URL.
        </p>
      </details>
      <details v-if="scaleValues.length">
        <summary>Map type, rating and status values</summary>
        <div class="mapping">
          <label v-for="{ key, value, list } in scaleValues" :key="key + ':' + value"
            >{{ fields[key] }} · {{ value }}
            <select
              :value="config.scales[key]?.[value] ?? ''"
              @change="update('scales', key, value, $event.target.value)"
            >
              <option value="">Use file value</option>
              <option v-for="option in list" :key="option" :value="option">
                {{ label(option) }}
              </option>
            </select>
          </label>
        </div>
        <p>
          Only the first 100 distinct values per field appear here. Row corrections take precedence.
        </p>
      </details>
      <p v-if="report.archive">
        Archive records retain their original data. Exclude unwanted rows or choose Replace from
        archive for full restoration.
      </p>
      <ChoiceButtons
        label="Row results"
        v-model="filter"
        :options="filters"
        @update:model-value="page = 0"
      />
      <div class="controls">
        <button type="button" @click="defaults" :disabled="dirty">Reset selection</button>
        <button type="button" @click="selected.clear()">Clear selection</button>
        <button v-if="page" type="button" @click="page--">Previous rows</button>
        <button v-if="(page + 1) * perPage < filtered.length" type="button" @click="page++">
          Next rows
        </button>
      </div>
      <p v-if="filtered.length > perPage">
        Rows {{ page * perPage + 1 }}–{{ page * perPage + visible.length }} of {{ filtered.length }}
      </p>
      <div v-for="r in visible" class="record" :key="r.number">
        <label
          ><input
            type="checkbox"
            v-model="selected"
            :value="r.number"
            :disabled="dirty || !r.allowed"
            :aria-label="'Select row ' + r.number"
          />
          <strong>{{ r.number }} · {{ states[r.state] }}</strong> {{ r.fields.title }}</label
        >
        <div v-if="r.fields.url">{{ r.fields.url }}</div>
        <p>{{ r.message }}</p>
        <p>
          {{ r.fields.media_type || 'Detect type' }} · {{ r.fields.rating || 'unrated' }} ·
          {{ r.fields.status || 'pending' }}
        </p>
        <p v-if="r.fields.creator || r.fields.release_year || r.fields.tags">
          {{ [r.fields.creator, r.fields.release_year, r.fields.tags].filter(Boolean).join(' · ') }}
        </p>
        <p
          v-for="key in ['edition', 'isbn', 'doi', 'openlibrary_work', 'openlibrary_edition']"
          :key="key"
          v-show="r.fields[key]"
        >
          {{ fields[key] }} · {{ r.fields[key] }}
        </p>
        <details v-if="!report.archive">
          <summary>Correct row {{ r.number }}</summary>
          <div class="mapping">
            <label v-for="(name, key) in fields" :key="key"
              >{{ name }}
              <select
                v-if="options[key]"
                :disabled="likes && key === 'rating'"
                :value="config.edits[r.number]?.[key] ?? r.fields[key] ?? ''"
                @change="update('edits', r.number, key, $event.target.value)"
              >
                <option value="">
                  {{
                    key === 'rating'
                      ? 'No rating'
                      : key === 'media_type'
                        ? 'Detect from link'
                        : 'Default'
                  }}
                </option>
                <option v-for="option in options[key]" :key="option" :value="option">
                  {{ label(option) }}
                </option>
              </select>
              <input
                v-else
                :value="config.edits[r.number]?.[key] ?? r.fields[key] ?? ''"
                @input="update('edits', r.number, key, $event.target.value)"
              />
            </label>
          </div>
        </details>
        <button
          type="button"
          v-if="r.allowed || config.excluded.includes(r.number)"
          @click="exclude(r.number)"
        >
          {{ config.excluded.includes(r.number) ? 'Include' : 'Exclude' }} row {{ r.number }}
        </button>
      </div>
    </template>
    <p v-if="dirty" role="status">Recheck rows to update the preview before importing.</p>
    <div class="actions">
      <button type="button" @click="emit('cancel')">Back</button>
      <button type="button" @click="check">Recheck rows</button>
      <button class="primary" type="button" :disabled="!selected.size || dirty" @click="commit">
        Import selected ({{ selected.size }})
      </button>
    </div>
  </fieldset>
</template>
<style scoped>
.review {
  overflow-wrap: anywhere;
  margin-block: 12px;
}
.record {
  border-top: 1px solid var(--line);
  padding: 12px 0;
}
.record p {
  margin: 5px 0;
}
details {
  margin: 10px 0;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
.mapping {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(180px, 100%), 1fr));
  gap: 10px;
  margin: 10px 0;
}
.mapping label,
.record label {
  margin: 0;
  min-width: 0;
}
.mapping input,
select {
  display: block;
  width: 100%;
  min-width: 0;
}
select {
  font: inherit;
  background: var(--paper);
  color: inherit;
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 10px 0;
}
</style>
