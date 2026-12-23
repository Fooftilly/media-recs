<script setup>
import { computed } from 'vue'
import { ChevronDown } from '@lucide/vue'
import { mediaGroups, mediaPages } from '../media'
import { useLibrary } from '../useLibrary'
import DropMenu from './DropMenu.vue'
import MediaSelect from './MediaSelect.vue'
const ui = useLibrary()
const current = computed(() => ui.filters.media_type || 'all')
const reading = Object.keys(mediaGroups['Books & reading'])
function used(id) {
  const counts = ui.info.media || {}
  if (id === 'all' || id === current.value) return true
  if (id === 'reading') return reading.filter((type) => counts[type]).length > 1
  return counts[id] > 0
}
const pages = computed(() => {
  const groups = { shown: [], more: [] }
  for (const [id, name] of Object.entries(mediaPages))
    groups[used(id) ? 'shown' : 'more'].push({ id, name })
  return groups
})
</script>
<template>
  <nav class="media-pages" aria-label="Media pages">
    <a
      v-for="{ id, name } in pages.shown"
      :key="id"
      :href="'#/media/' + id"
      :aria-current="current === id ? 'page' : undefined"
      >{{ name }}</a
    >
    <DropMenu v-if="pages.more.length" class="more-pages">
      <template #label>More types<ChevronDown /></template>
      <a v-for="{ id, name } in pages.more" :key="id" :href="'#/media/' + id">{{ name }}</a>
    </DropMenu>
  </nav>
  <div class="media-filter">
    <MediaSelect :model-value="ui.filters.media_type" @update:model-value="ui.goToMedia" filter />
  </div>
</template>
<style scoped>
.media-pages {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin: 0 0 8px;
}
.media-pages a,
.more-pages :deep(summary) {
  font-size: 14px;
  font-weight: 500;
  color: inherit;
  padding: 6px 10px;
  text-decoration: none;
  border-radius: 16px;
}
.media-pages a:hover,
.more-pages :deep(summary:hover) {
  background: var(--surface);
}
.media-pages a[aria-current] {
  color: var(--on-selected);
  background: var(--selected);
}
.more-pages :deep(svg.lucide) {
  width: 16px;
  height: 16px;
}
.more-pages a {
  display: block;
}
.media-filter {
  display: none;
}
@media (max-width: 840px) {
  .media-pages {
    display: none;
  }
  .media-filter {
    display: block;
  }
}
</style>
