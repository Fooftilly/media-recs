<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'
import ScreenDetails from './ScreenDetails.vue'
const props = defineProps({ type: { type: String, required: true }, fallback: String })
const screen = defineModel('screen')
const title = defineModel('title')
const year = defineModel('year')
const creator = defineModel('creator')
const ui = useLibrary()
const provider = computed(() => (props.type === 'tv_show' ? 'TVmaze' : 'Wikidata'))
const query = ref(title.value || screen.value?.title || props.fallback || '')
const edited = ref(false)
watch(title, (value) => {
  if (!edited.value) query.value = value || props.fallback || ''
})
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
watch(query, reset, { flush: 'sync' })
onBeforeUnmount(reset)
async function search() {
  reset()
  if (!query.value.trim()) return
  request = new AbortController()
  const { signal } = request
  loading.value = true
  try {
    const rows = await ui.api(
      '/screen/search',
      'POST',
      { title: query.value.trim(), media_type: props.type },
      { signal, standalone: true },
    )
    if (!signal.aborted) results.value = rows
  } catch (e) {
    if (!signal.aborted) error.value = e.message
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
// Keep the owner's input when previewing a different match or undoing a choice.
const filled = new Map()
function clearMatch() {
  screen.value = null
  for (const [field, value] of filled) {
    if (field.value === value) field.value = ''
  }
  filled.clear()
}
function choose(match) {
  reset()
  clearMatch()
  screen.value = match
  for (const [field, value] of [
    [title, match.title],
    [year, match.year],
    [creator, match.director?.length <= 200 ? match.director : null],
  ]) {
    if (value && !String(field.value || '').trim()) {
      field.value = value
      filled.set(field, value)
    }
  }
}
</script>
<template>
  <section class="lookup">
    <h3>{{ type === 'tv_show' ? 'TV show' : 'Film' }} metadata</h3>
    <template v-if="screen">
      <ScreenDetails :record="screen" />
      <button type="button" @click="clearMatch">Remove match</button>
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
    <button type="button" :disabled="loading || !query.trim()" @click="search">
      {{ loading ? 'Searching…' : 'Search ' + provider }}
    </button>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="results?.length === 0" role="status">
      No matches. Try another title or enter details manually.
    </p>
    <div class="match" v-for="match in results" :key="match.source_id">
      <ScreenDetails :record="match" />
      <button type="button" @click="choose(match)">
        Use {{ match.title }} {{ match.year || '' }}
      </button>
    </div>
  </section>
</template>
<style scoped>
.lookup,
.match {
  border-top: 1px solid #d8dadf;
  margin: 12px 0;
  padding-top: 10px;
}
.lookup label {
  margin-top: 12px;
}
</style>
