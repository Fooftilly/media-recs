<script setup>
import { ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'

const ui = useLibrary()
const cursors = ref([])
const page = ref(null)
const error = ref('')
const retry = ref(0)
watch(
  () => [cursors.value.at(-1), ui.info.overview_version, retry.value],
  async ([before], _, onCleanup) => {
    const controller = new AbortController()
    const { signal } = controller
    onCleanup(() => controller.abort())
    error.value = ''
    page.value = null
    try {
      const result = await ui.api(
        '/sessions?limit=10' + (before ? '&before=' + before : ''),
        'GET',
        undefined,
        {
          signal,
          standalone: true,
        },
      )
      if (!signal.aborted) page.value = result
    } catch (e) {
      if (!signal.aborted) error.value = e.message
    }
  },
  { immediate: true },
)
function show(id) {
  Object.assign(ui, {
    query: '',
    filter: 'all',
    group: null,
    filters: { session_id: id },
    panel: '',
  })
  window.scrollTo(0, 0)
}
</script>

<template>
  <h2>Recommendation sessions</h2>
  <div v-if="error" class="actions">
    <p role="alert">{{ error }}</p>
    <button @click="retry++">Retry</button>
  </div>
  <p v-else-if="!page" role="status">Loading sessions…</p>
  <template v-else>
    <p v-if="!page.sessions.length">
      {{
        cursors.length
          ? 'No earlier sessions.'
          : 'New recommendations will appear here after your assistant saves them.'
      }}
    </p>
    <section v-for="row in page.sessions" :key="row.id" class="batch">
      <div>
        <strong>{{ row.brief || 'Session #' + row.id }}</strong>
        <p>
          {{ row.created }} UTC · {{ row.mode.replaceAll('_', ' ')
          }}<span v-if="row.agent"> · {{ row.agent }}</span
          ><span v-if="row.model"> · {{ row.model }}</span>
        </p>
        <p v-if="row.signals">{{ row.signals }}</p>
        <p>
          {{ row.picks }} saved · {{ row.rated }} rated · {{ row.liked }} liked ·
          {{ row.watched }} completed · {{ row.dismissed }} dismissed
        </p>
      </div>
      <button @click="show(row.id)">View picks #{{ row.id }}</button>
    </section>
    <div class="actions" v-if="cursors.length || page.next_before">
      <button v-if="cursors.length" @click="cursors.pop()">Newer sessions</button>
      <button v-if="page.next_before" @click="cursors.push(page.next_before)">
        Older sessions
      </button>
    </div>
  </template>
</template>

<style scoped>
.batch {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
  overflow-wrap: anywhere;
  padding: 0.85rem 0;
  border-top: 1px solid var(--line);
}
.batch p {
  margin: 0.3rem 0;
}
</style>
