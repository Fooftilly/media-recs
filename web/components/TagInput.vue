<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { useLibrary } from '../useLibrary'
defineOptions({ inheritAttrs: false })
const props = defineProps({ exclude: { type: Array, default: () => [] }, caption: String })
const text = defineModel({ type: String, required: true })
const ui = useLibrary()
const id = useId()
const root = ref(null)
const input = ref(null),
  cursor = ref(0),
  open = ref(false),
  active = ref(-1)
const normalize = (value) => value.normalize('NFC').trim().replace(/\s+/g, ' ').toLowerCase()
const catalog = computed(() => (ui.info.tags || []).map((tag) => [tag, normalize(tag)]))
const parts = computed(() => text.value.split(','))
const index = computed(() => text.value.slice(0, cursor.value).split(',').length - 1)
const matches = computed(() => {
  if (!open.value) return []
  const query = normalize(parts.value[index.value] || '')
  if (!query) return []
  const used = new Set(
    [...props.exclude, ...parts.value.filter((_, i) => i !== index.value)].map(normalize),
  )
  const first = [],
    more = []
  for (const [tag, key] of catalog.value) {
    if (used.has(key) || tag.includes(',')) continue
    if (key.startsWith(query)) first.push(tag)
    else if (more.length < 8 && key.includes(query)) more.push(tag)
    if (first.length === 8) break
  }
  return [...first, ...more].slice(0, 8)
})
watch(matches, () => {
  active.value = -1
})
function search() {
  cursor.value = input.value.selectionStart
  open.value = true
}
// A pointer press outside the suggestions can blur the input before the
// click. Keep the dialog geometry stable until the press has finished.
let outsidePointer = null
let releaseTimer
function pointerDown(event) {
  clearTimeout(releaseTimer)
  outsidePointer = open.value && !root.value?.contains(event.target) ? event.pointerId : null
}
function finishPointer(event) {
  if (event.pointerId !== outsidePointer) return
  // The click follows pointerup. Do not remove in-flow suggestions mid-click.
  releaseTimer = setTimeout(() => {
    outsidePointer = null
    if (document.activeElement !== input.value) open.value = false
  }, 0)
}
function blur() {
  if (outsidePointer === null) open.value = false
}
onMounted(() => {
  document.addEventListener('pointerdown', pointerDown, true)
  document.addEventListener('pointerup', finishPointer, true)
  document.addEventListener('pointercancel', finishPointer, true)
})
onBeforeUnmount(() => {
  clearTimeout(releaseTimer)
  document.removeEventListener('pointerdown', pointerDown, true)
  document.removeEventListener('pointerup', finishPointer, true)
  document.removeEventListener('pointercancel', finishPointer, true)
})
function select(tag) {
  const values = [...parts.value]
  const at = index.value
  values[at] = tag
  const done =
    values
      .slice(0, at + 1)
      .map((v) => v.trim())
      .join(', ') + ', '
  text.value =
    done +
    values
      .slice(at + 1)
      .map((v) => v.trim())
      .join(', ')
  open.value = false
  nextTick(() => {
    input.value?.focus()
    input.value?.setSelectionRange(done.length, done.length)
    cursor.value = done.length
  })
}
function onKey(e) {
  if (e.isComposing || !matches.value.length) return
  const key = e.key
  if (key === 'ArrowDown' || key === 'ArrowUp') {
    const n = matches.value.length
    active.value =
      key === 'ArrowDown' ? (active.value + 1) % n : active.value <= 0 ? n - 1 : active.value - 1
    nextTick(() =>
      document.getElementById(id + '-' + active.value)?.scrollIntoView({ block: 'nearest' }),
    )
  } else if (key === 'Escape') open.value = false
  else if (key === 'Enter' && active.value >= 0) select(matches.value[active.value])
  else return
  e.preventDefault()
  e.stopPropagation()
}
</script>
<template>
  <div ref="root" class="tag-input">
    <label v-if="caption" :for="id">{{ caption }}</label>
    <input
      ref="input"
      :id="id"
      v-bind="$attrs"
      v-model="text"
      role="combobox"
      aria-autocomplete="list"
      autocomplete="off"
      :aria-expanded="!!matches.length"
      :aria-controls="id + '-list'"
      :aria-activedescendant="active >= 0 ? id + '-' + active : undefined"
      @input="search"
      @click="search"
      @focus="search"
      @blur="blur"
      @keydown="onKey"
      @keyup.left="search"
      @keyup.right="search"
      @keyup.home="search"
      @keyup.end="search"
    />
    <div
      v-show="matches.length"
      :id="id + '-list'"
      role="listbox"
      aria-label="Matching tags"
      class="suggestions"
    >
      <button
        v-for="(tag, i) in matches"
        :key="tag"
        :id="id + '-' + i"
        type="button"
        tabindex="-1"
        role="option"
        :aria-selected="active === i"
        @mousedown.prevent
        @click="select(tag)"
      >
        {{ tag }}
      </button>
    </div>
    <span class="caption"><slot /></span>
  </div>
</template>
<style scoped>
.tag-input {
  min-width: 0;
  flex: 1 1 190px;
}
.tag-input label {
  margin: 16px 0 0;
}
.suggestions {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  padding: 7px 0;
  max-height: 120px;
  overflow: auto;
}
.suggestions button {
  border: 1px solid var(--line);
  padding: 6px 10px;
  border-radius: 20px;
  font-size: 13px;
  max-width: 100%;
  overflow-wrap: anywhere;
  white-space: normal;
}
.suggestions button:is(:hover, [aria-selected='true']) {
  background: var(--accent);
  color: white;
}
</style>
