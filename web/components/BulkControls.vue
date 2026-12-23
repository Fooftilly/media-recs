<script setup>
import TagInput from './TagInput.vue'
import { useLibrary, options, ratings, statusOptions } from '../useLibrary'
import { creditLabel } from '../media'
import ChoiceButtons from './ChoiceButtons.vue'
import { ref, computed, toRefs, watch, onMounted, onUnmounted } from 'vue'
import { X, ChevronDown, CheckCheck, Shuffle } from '@lucide/vue'
const ui = useLibrary()
const { info, sort, checked } = toRefs(ui)
const operation = ref('rate'),
  bulkValue = ref(null)
const minimized = ref(false)
const visibleCount = computed(() =>
  ui.pageReady ? info.value.items.filter((i) => checked.value.includes(i.id)).length : 0,
)
const partial = computed(
  () => visibleCount.value > 0 && visibleCount.value < info.value.items.length,
)
function clearOnEscape(event) {
  if (
    event.key !== 'Escape' ||
    event.defaultPrevented ||
    ui.writing ||
    !ui.checked.length ||
    document.querySelector('dialog[open]')
  )
    return
  if (event.target.closest?.('textarea,input:not([type=checkbox])')) return
  ui.clearSelection()
}
onMounted(() => window.addEventListener('keydown', clearOnEscape))
onUnmounted(() => window.removeEventListener('keydown', clearOnEscape))
const groups = computed(() => ui.info.groups)
watch(operation, () => {
  bulkValue.value = operation.value === 'tag' ? '' : null
})
watch(
  () => checked.value.length,
  (count) => {
    if (!count) {
      operation.value = 'rate'
      bulkValue.value = null
      minimized.value = false
    }
  },
)
const valid = computed(() => {
  if (operation.value === 'favorite') return ['set', 'clear'].includes(bulkValue.value)
  if (operation.value === 'rate') return bulkValue.value !== null
  if (operation.value === 'group') return groups.value.some((g) => g.id === bulkValue.value)
  if (operation.value === 'status')
    return options.status.some((s) => (s.id ?? s) === bulkValue.value)
  if (operation.value === 'tag') return /[^,\s]/.test(bulkValue.value)
  return true
})
const first = computed(() => (ui.page - 1) * ui.batchSize + 1)
function start() {
  ui.goToPage(1)
  window.scrollTo(0, 0)
}
function shuffle() {
  ui.seed = Math.floor(Math.random() * 2 ** 31)
}
function togglePage(on) {
  if (!ui.pageReady) return
  for (const item of ui.info.items) {
    if (checked.value.includes(item.id) !== on) ui.toggle(item, on)
  }
}
function bulk() {
  if (!ui.pageReady || !valid.value || !ui.checked.length) return
  const action = operation.value
  if (action === 'delete') {
    if (
      confirm(
        'Move to the recycle bin all ' +
          ui.checked.length +
          ' selected items, including selections outside this view?',
      )
    )
      ui.recycleItems(ui.checked, ui.versions)
    return
  }
  const body = {
    ids: ui.checked,
    versions: ui.versions,
    action,
    value: String(bulkValue.value ?? ''),
  }
  if (action === 'tag')
    body.tags = bulkValue.value
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean)
  if (action === 'group') body.group_id = Number(bulkValue.value)
  ui.run(async () => {
    await ui.api('/bulk', 'POST', body)
    ui.clearSelection()
    ui.notice = 'Selection updated'
  })
}
</script>
<template>
  <div class="toolbar" v-if="info.total || info.stats.total || checked.length">
    <div v-if="ui.browsing === 'scroll' && ui.pageReady && info.total" class="position">
      <span role="status">{{ first }}–{{ first + info.items.length - 1 }} of {{ info.total }}</span>
      <button v-if="ui.page > 1" @click="start">Back to start</button>
    </div>
    <label v-if="!ui.filters.continue_view" class="sort"
      >Sort
      <select v-model="sort" @change="sort === 'Random' && shuffle()">
        <option v-for="name in ['Newest', 'Oldest', 'Title', 'Published']" :key="name">
          {{ name }}
        </option>
        <option value="Channel">{{ creditLabel(ui.filters.media_type) }}</option>
        <option v-for="name in ['Rating', 'Shortest', 'Longest', 'Finished', 'Random']" :key="name">
          {{ name }}
        </option>
      </select></label
    >
    <button
      v-if="sort === 'Random' && !ui.filters.continue_view"
      class="icon"
      aria-label="Shuffle again"
      title="Shuffle again"
      @click="shuffle"
    >
      <Shuffle />
    </button>
    <label class="select-page"
      ><input
        type="checkbox"
        :disabled="!ui.pageReady || !info.items.length"
        :indeterminate="partial"
        :checked="visibleCount > 0 && visibleCount === info.items.length"
        @change="togglePage($event.target.checked)"
      />
      {{
        ui.browsing === 'scroll' ? 'Select loaded (' + info.items.length + ')' : 'Select page'
      }}</label
    >
  </div>
  <section v-if="checked.length" class="selection" aria-label="Selected links">
    <div class="selection-head">
      <CheckCheck />
      <strong aria-live="polite">{{ checked.length }} selected</strong>
      <span v-if="ui.pageReady && visibleCount !== checked.length"
        >{{ checked.length - visibleCount }}
        {{ ui.browsing === 'scroll' ? 'outside view' : 'off page' }}</span
      >
      <button
        class="icon"
        type="button"
        :aria-label="minimized ? 'Show actions' : 'Minimize actions'"
        :aria-expanded="!minimized"
        @click="minimized = !minimized"
      >
        <ChevronDown />
      </button>
      <button type="button" class="clear" @click="ui.clearSelection()"><X />Clear</button>
    </div>
    <form class="bulk" v-show="!minimized" @submit.prevent="bulk">
      <ChoiceButtons
        label="Bulk action"
        v-model="operation"
        :options="[
          'rate',
          'favorite',
          'status',
          'tag',
          'group',
          'refresh',
          { id: 'delete', label: 'Move to recycle bin' },
        ]"
      />
      <ChoiceButtons
        v-if="operation === 'rate'"
        label="Bulk rating"
        v-model="bulkValue"
        :options="[{ id: '', label: 'Unrated' }, ...ratings]"
      />
      <ChoiceButtons
        v-if="operation === 'favorite'"
        label="Bulk favorite"
        v-model="bulkValue"
        :options="[
          { id: 'set', label: 'Add to Favorites' },
          { id: 'clear', label: 'Remove from Favorites' },
        ]"
      />
      <ChoiceButtons
        v-if="operation === 'status'"
        label="Bulk status"
        v-model="bulkValue"
        :options="statusOptions(ui.filters.media_type)"
      />
      <TagInput
        v-if="operation === 'tag'"
        required
        v-model="bulkValue"
        aria-label="Tags for selected links"
        placeholder="Comma-separated tags"
      />
      <template v-if="operation === 'group'">
        <ChoiceButtons
          class="scroll-choices"
          label="Bulk group"
          v-model="bulkValue"
          :options="groups.map((g) => ({ id: g.id, label: g.name }))"
        />
        <p v-if="!groups.length">Create a group first.</p>
      </template>
      <p v-if="operation === 'delete'" class="blocked">
        Move selected items and their feedback to the recycle bin?
      </p>
      <p v-if="operation === 'refresh'">Request fresh metadata from the sources.</p>
      <button
        :disabled="!ui.pageReady || !valid"
        :class="operation === 'delete' ? 'danger' : 'primary'"
      >
        Apply to {{ checked.length }}
      </button>
    </form>
  </section>
</template>
<style scoped>
.position {
  color: var(--muted);
  font-size: 13px;
}
.position button {
  position: fixed;
  right: 18px;
  top: calc(var(--top) + 8px);
  z-index: 2;
  color: var(--ink);
  box-shadow: 0 2px 10px #11131a22;
  min-height: 30px;
  padding-block: 5px;
}
.sort {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
  font-size: 13px;
}
</style>
