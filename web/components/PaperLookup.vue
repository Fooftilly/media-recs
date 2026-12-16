<script setup>
import { ref, watch } from 'vue'
import { useCatalog } from '../useCatalog'
import PaperDetails from './PaperDetails.vue'
const props = defineProps({ enabled: Boolean, original: String })
const identity = defineModel({ required: true })
const title = defineModel('title')
const creator = defineModel('creator')
const year = defineModel('year')
const query = ref(''),
  author = ref(''),
  doi = ref(''),
  permission = ref(false)
const { results, loading, error, picker, lookup, reset, suggest } = useCatalog(
  [query, author, doi, permission, () => props.enabled, () => props.original],
  title,
  creator,
  year,
)
watch(
  doi,
  () => {
    permission.value = false
  },
  { flush: 'sync' },
)
function openPicker() {
  if (picker.value.open) return
  if (!query.value) query.value = title.value
  if (!author.value) author.value = (creator.value || '').slice(0, 160)
  if (!doi.value)
    doi.value =
      identity.value.doi ||
      identity.value.paper?.doi ||
      (/^https?:\/\/(?:(?:dx|www)\.)?doi\.org\.?\//i.test(props.original)
        ? props.original.split(/[?#]/)[0]
        : '')
}
function resolve() {
  if (doi.value.trim())
    lookup('/papers/search', { doi: doi.value, abstract_permitted: permission.value })
}
function search() {
  if (query.value.trim() || author.value.trim())
    lookup('/papers/search', { title: query.value, author: author.value })
}
function choose(paper, source) {
  const draft = identity.value
  if (paper) {
    if (draft.paper?.doi === paper.doi && draft.paper.abstract && !paper.abstract)
      paper = { ...paper, abstract: draft.paper.abstract }
    suggest(paper)
  }
  // Keep a publisher link tied to its DOI if the owner picks a different version next.
  identity.value = source
    ? { ...draft, doi: draft.doi || paper.doi, paper, sources: [...draft.sources, source] }
    : { ...draft, paper }
  reset()
  permission.value = false
  if (picker.value) picker.value.open = false
}
function canAttach(source) {
  return (
    source &&
    identity.value.sources.length < 8 &&
    source.url !== props.original &&
    !identity.value.sources.some((s) => s.url === source.url)
  )
}
</script>
<template>
  <section class="papers">
    <template v-if="identity.paper">
      <PaperDetails :record="identity.paper" />
      <button type="button" @click="choose(null)">Remove paper match</button>
      <p>
        Removal keeps saved identifiers, links and library fields. Change a saved DOI below only to
        correct the identity.
      </p>
    </template>
    <details ref="picker" v-if="enabled">
      <summary @click="openPicker">Find a paper on Crossref</summary>
      <p>
        Each button sends the DOI or the title and author to Crossref, even when automatic requests
        are off. Leave this closed for a manual record.
      </p>
      <label
        >DOI or DOI URL<input
          v-model.trim="doi"
          maxlength="512"
          placeholder="10.…/…"
          @keydown.enter.prevent="resolve"
      /></label>
      <label class="permission"
        ><input type="checkbox" v-model="permission" :disabled="!doi.trim()" /> I have permission to
        save and share this DOI’s abstract with connected agents and in exports. Include it if
        available.</label
      >
      <button type="button" :disabled="loading || !doi.trim()" @click="resolve">Look up DOI</button>
      <label
        >Paper search title<input v-model="query" maxlength="250" @keydown.enter.prevent="search"
      /></label>
      <label
        >Paper author<input v-model="author" maxlength="160" @keydown.enter.prevent="search"
      /></label>
      <button type="button" :disabled="loading || !(query.trim() || author.trim())" @click="search">
        Search Crossref
      </button>
      <p role="status" v-if="loading">Checking Crossref…</p>
      <p role="alert" v-if="error">{{ error }}</p>
      <template v-if="results">
        <p v-if="!results.length" role="status">
          No matching Crossref record. Check the DOI, try a title search or enter details manually.
          Other registries may hold this DOI.
        </p>
        <p v-else>
          Check the DOI and version. Preprints and corrections can have different DOIs. Links do not
          confirm full-text access or reuse rights.
        </p>
        <div class="result" v-for="{ paper, source } in results" :key="paper.doi">
          <PaperDetails :record="paper" />
          <button type="button" @click="choose(paper)">Use {{ paper.doi }}</button>
          <template v-if="canAttach(source)">
            <p>Publisher link · {{ source.url }}</p>
            <button type="button" @click="choose(paper, source)">
              Use {{ paper.doi }} and attach publisher link
            </button>
          </template>
        </div>
      </template>
    </details>
  </section>
</template>
<style scoped>
.papers {
  margin: 12px 0;
  border-block: 1px solid var(--line);
  padding: 12px 0;
  overflow-wrap: anywhere;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
.result {
  border-top: 1px solid var(--line);
  padding: 8px 0;
}
.permission {
  font-weight: 400;
}
button {
  white-space: normal;
  height: auto;
  min-height: 40px;
  max-width: 100%;
  overflow-wrap: anywhere;
}
</style>
