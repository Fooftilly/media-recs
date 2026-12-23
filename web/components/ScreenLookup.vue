<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'
import ScreenDetails from './ScreenDetails.vue'
const props = defineProps({
  type: { type: String, required: true },
  fallback: String,
  screen: Object,
  title: String,
})
const emit = defineEmits(['choose'])
const ui = useLibrary()
const fallbackProvider = computed(() => (props.type === 'tv_show' ? 'TVmaze' : 'Wikidata'))
const selection = ref('')
const configured = ref(null)
const provider = computed(
  () => selection.value || (configured.value ? 'TMDB' : fallbackProvider.value),
)
const locale = ref(props.screen?.locale || localStorage.getItem('media-recs-locale') || 'en-US')
const status = new AbortController()
ui.api('/screen/providers', 'GET', undefined, { standalone: true, signal: status.signal })
  .then((value) => {
    if (!status.signal.aborted) configured.value = value.tmdb
  })
  .catch(() => {
    if (!status.signal.aborted) configured.value = false
  })
onBeforeUnmount(() => status.abort())
const query = ref(props.title || props.screen?.title || props.fallback || '')
const edited = ref(false)
watch(
  () => props.title,
  (value) => {
    if (!edited.value) query.value = value || props.fallback || ''
  },
)
const results = ref(null)
const error = ref('')
const loading = ref(false)
let request
function reset() {
  request?.abort()
  loading.value = false
  results.value = null
  error.value = ''
}
watch([query, selection, locale], reset, { flush: 'sync' })
onBeforeUnmount(reset)
async function requestData(path, body, apply) {
  request?.abort()
  request = new AbortController()
  const { signal } = request
  loading.value = true
  error.value = ''
  try {
    const result = await ui.api('/screen/' + path, 'POST', body, { signal, standalone: true })
    if (!signal.aborted) apply(result)
  } catch (e) {
    if (!signal.aborted) error.value = e.message
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
function search() {
  reset()
  if (!query.value.trim() || (configured.value === null && !selection.value)) return
  selection.value = provider.value
  const body = { title: query.value.trim(), media_type: props.type }
  if (provider.value === 'TMDB') {
    if (!/^[a-z]{2}(-[A-Z]{2})?$/.test(locale.value)) {
      error.value = 'Use a language code such as en-US or sr-RS.'
      return
    }
    localStorage.setItem('media-recs-locale', locale.value)
    Object.assign(body, { provider: 'TMDB', locale: locale.value })
  }
  requestData('search', body, (rows) => (results.value = rows))
}
function loadMatch(match) {
  if (match.provider === 'TMDB') {
    requestData(
      'tmdb',
      { tmdb_type: match.tmdb_type, source_id: match.source_id, locale: locale.value },
      choose,
    )
  } else if (match.provider === 'TVmaze' && match === props.screen) {
    requestData('tvmaze', { source_id: match.source_id }, choose)
  } else choose(match)
}
function supplement() {
  const original = props.screen
  const wikidata_id = original.wikidata_id || original.source_id
  requestData('wikidata', { wikidata_id }, (extra) => {
    if (original.imdb_id && extra.imdb_id && original.imdb_id !== extra.imdb_id) {
      error.value = 'The IMDb IDs differ. Kept the current match.'
      return
    }
    const updated = { ...original }
    for (const [key, value] of Object.entries(extra)) {
      if (original.tmdb_type === 'tv' && key === 'runtime_minutes') continue
      if (key === 'commons_file' && original.poster_path) continue
      if (!updated[key] || updated[key].length === 0) updated[key] = value
    }
    choose(updated)
  })
}
function choose(match) {
  reset()
  emit('choose', match)
}
</script>
<template>
  <section class="lookup">
    <h3>{{ type === 'tv_show' ? 'TV show' : 'Film' }} metadata</h3>
    <template v-if="screen">
      <ScreenDetails :record="screen" />
      <button
        v-if="screen.provider !== 'Wikidata'"
        type="button"
        :disabled="loading"
        @click="loadMatch(screen)"
      >
        Refresh {{ screen.provider }} details and cover
      </button>
      <button
        v-if="screen.wikidata_id || screen.provider === 'Wikidata'"
        type="button"
        :disabled="loading"
        @click="supplement"
      >
        Fill gaps from Wikidata
      </button>
      <button type="button" @click="choose(null)">Remove match</button>
    </template>
    <label
      >Metadata provider
      <select :value="provider" @change="selection = $event.target.value">
        <option>TMDB</option>
        <option>{{ fallbackProvider }}</option>
      </select>
    </label>
    <template v-if="provider === 'TMDB'">
      <p v-if="!configured">
        Run <code>./start.py --configure-tmdb</code> to enable TMDB, or choose
        {{ fallbackProvider }} without a key.
      </p>
      <label
        >Metadata locale<input v-model.trim="locale" maxlength="5" placeholder="en-US"
      /></label>
      <small
        >Use a title or IMDb ID. Selecting a result requests its credits and details from
        TMDB.</small
      >
    </template>
    <label
      >Search title<input
        v-model="query"
        maxlength="250"
        @input="edited = true"
        @keydown.enter.prevent="search"
    /></label>
    <p>
      Search sends this title to {{ provider }}. Choosing a match fills empty fields. Save to keep
      it.
    </p>
    <button
      type="button"
      :disabled="loading || !query.trim() || (configured === null && !selection)"
      @click="search"
    >
      {{ loading ? 'Searching…' : 'Search ' + provider }}
    </button>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="results?.length === 0" role="status">
      No matches. Try another title or enter details manually.
    </p>
    <div class="match" v-for="match in results" :key="match.source_id">
      <ScreenDetails :record="match" />
      <button type="button" :disabled="loading" @click="loadMatch(match)">
        Use {{ match.title }} {{ match.year || '' }}
      </button>
    </div>
  </section>
</template>
<style scoped>
.lookup,
.match {
  border-top: 1px solid var(--line);
  margin: 12px 0;
  padding-top: 10px;
}
.lookup label {
  margin-top: 12px;
}
</style>
