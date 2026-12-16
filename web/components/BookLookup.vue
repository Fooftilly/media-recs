<script setup>
import { ref, watch, onBeforeUnmount } from 'vue'
import { useLibrary } from '../useLibrary'
import BookDetails from './BookDetails.vue'
const props = defineProps({ enabled: Boolean })
const identity = defineModel({ required: true })
const title = defineModel('title')
const creator = defineModel('creator')
const year = defineModel('year')
const ui = useLibrary()
const query = ref(title.value || ''),
  author = ref((creator.value || '').slice(0, 160)),
  isbn = ref(identity.value.isbn || '')
const results = ref(null),
  loading = ref(false),
  error = ref(''),
  page = ref(1)
const picker = ref(null)
const filled = new Map()
let request
function reset() {
  request?.abort()
  loading.value = false
  results.value = null
  error.value = ''
}
watch([query, author, isbn, () => props.enabled], reset, { flush: 'sync' })
onBeforeUnmount(reset)
async function lookup(path, body) {
  reset()
  request = new AbortController()
  const { signal } = request
  loading.value = true
  try {
    const result = await ui.api('/books/' + path, 'POST', body, { standalone: true, signal })
    if (!signal.aborted) {
      results.value = result
      page.value = body.page || 1
    }
  } catch (e) {
    if (!signal.aborted) error.value = e.message
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
function search() {
  if (!query.value.trim() && !author.value.trim()) return
  lookup('search', { title: query.value, author: author.value })
}
function editions(work, n = 1) {
  lookup('editions', { work, page: n })
}
function choose(book) {
  const draft = identity.value
  if (book) {
    // Switching editions may replace our suggestions, never an owner's edits.
    for (const [field, value] of [
      [title, book.title],
      [creator, book.authors?.[0] || ''],
      [year, book.year || ''],
    ]) {
      if (!String(field.value || '').trim() || field.value === filled.get(field)) {
        field.value = value
        filled.set(field, value)
      }
    }
  }
  identity.value = { ...draft, book }
  reset()
  if (picker.value) picker.value.open = false
}
function openPicker() {
  if (picker.value.open) return
  if (!query.value) query.value = title.value
  if (!author.value) author.value = (creator.value || '').slice(0, 160)
  if (!isbn.value) isbn.value = identity.value.isbn || ''
}
</script>
<template>
  <section class="books">
    <template v-if="identity.book">
      <BookDetails :record="identity.book" />
      <button type="button" @click="choose(null)">Remove book match</button>
      <p>
        Removal keeps your library fields and saved identifiers. Edit identifiers below to change
        editions.
      </p>
    </template>
    <details v-if="enabled" ref="picker">
      <summary @click="openPicker">Find a book on Open Library</summary>
      <p>
        Search sends these terms to Open Library, even when automatic requests are off. You can save
        manually without searching.
      </p>
      <label
        >Book search title<input v-model="query" maxlength="250" @keydown.enter.prevent="search"
      /></label>
      <label
        >Book author<input v-model="author" maxlength="160" @keydown.enter.prevent="search"
      /></label>
      <button type="button" :disabled="loading || !(query.trim() || author.trim())" @click="search">
        Search Open Library
      </button>
      <label
        >Search by ISBN<input
          v-model="isbn"
          maxlength="32"
          @keydown.enter.prevent="isbn.trim() && lookup('search', { isbn })"
      /></label>
      <button type="button" :disabled="loading || !isbn.trim()" @click="lookup('search', { isbn })">
        Find edition by ISBN
      </button>
      <p v-if="loading" role="status">Looking up books…</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <template v-if="results">
        <p>
          Check the work, language and edition. Choosing a match fills empty library fields.
          Existing identifiers must agree.
        </p>
        <template v-if="results.work">
          <BookDetails :record="results.work" />
          <button type="button" @click="choose(results.work)">Use work</button>
          <button type="button" @click="search">Back to works</button>
        </template>
        <p v-if="!results.matches.length" role="status">
          No matches. Try another search or enter details manually.
        </p>
        <div v-for="book in results.matches" :key="book.edition_id || book.work_id" class="result">
          <BookDetails :record="book" />
          <button v-if="book.edition_id" type="button" @click="choose(book)">
            Use edition {{ book.edition_id }}
          </button>
          <button v-else type="button" @click="editions(book)">
            Review work and editions · {{ book.work_id }}
          </button>
        </div>
        <div v-if="results.work" class="actions">
          <button v-if="page > 1" type="button" @click="editions(results.work, page - 1)">
            Previous editions
          </button>
          <button v-if="results.more" type="button" @click="editions(results.work, page + 1)">
            More editions
          </button>
        </div>
      </template>
    </details>
  </section>
</template>
<style scoped>
.books {
  margin: 12px 0;
  border-block: 1px solid var(--line);
  padding: 12px 0;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
.result {
  border-top: 1px solid var(--line);
  padding: 8px 0;
}
button {
  white-space: normal;
  height: auto;
  min-height: 40px;
  max-width: 100%;
  overflow-wrap: anywhere;
}
</style>
