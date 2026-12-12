<script setup>
import { useLibrary, options } from '../useLibrary'
import { toRefs } from 'vue'
import ChoiceButtons from './ChoiceButtons.vue'
const ui = useLibrary()
const { filters } = toRefs(ui)
const names = { kind: 'Content', status: 'Status', source: 'Source', metadata_status: 'Metadata' }
function reset() {
  Object.assign(ui, { filters: {}, query: '', filter: 'all', group: null })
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
  <div class="grid">
    <label>Channel<input v-model.trim="filters.channel" /></label>
    <label>Tag<input v-model.trim="filters.tag" /></label>
    <label>Added from<input type="date" v-model="filters.since" /></label>
    <label>Added through<input type="date" v-model="filters.until" /></label>
  </div>
  <div
    class="choices scroll-choices"
    v-if="ui.info.tags.length"
    role="group"
    aria-label="Saved tags"
  >
    <button
      v-for="tag in ui.info.tags"
      :key="tag"
      :aria-pressed="filters.tag === tag"
      @click="filters.tag = filters.tag === tag ? '' : tag"
    >
      {{ tag }}
    </button>
  </div>
  <button @click="reset">Reset filters</button>
</template>
