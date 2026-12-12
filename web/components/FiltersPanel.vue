<script setup>
import { useLibrary, options } from '../useLibrary'
import { toRefs } from 'vue'
const ui = useLibrary()
const { filters } = toRefs(ui)
function reset() {
  Object.assign(ui, { filters: {}, query: '', filter: 'all', group: null })
}
</script>
<template>
  <div class="grid">
    <label v-for="(values, key) in options" :key="key"
      >{{ key }}
      <select v-model="filters[key]">
        <option value="">All</option>
        <option v-for="value in values" :key="value">{{ value }}</option>
      </select>
    </label>
    <label>Channel<input v-model.trim="filters.channel" /></label>
    <label>Tag<input v-model.trim="filters.tag" list="saved-tags" /></label>
    <label>Added from<input type="date" v-model="filters.since" /></label>
    <label>Added through<input type="date" v-model="filters.until" /></label>
  </div>
  <button @click="reset">Reset filters</button>
</template>
