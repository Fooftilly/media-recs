<script setup>
import { mediaPages } from '../media'
import { useLibrary } from '../useLibrary'
import MediaSelect from './MediaSelect.vue'
const ui = useLibrary()
</script>
<template>
  <nav class="media-pages" aria-label="Media pages">
    <a
      v-for="(name, id) in mediaPages"
      :key="id"
      :href="'#/media/' + id"
      :aria-current="(ui.filters.media_type || 'all') === id ? 'page' : undefined"
      >{{ name }}</a
    >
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
  margin: 12px 0 18px;
}
.media-pages a {
  font-size: 14px;
  font-weight: 500;
  color: inherit;
  padding: 6px 10px;
  text-decoration: none;
  border-radius: 16px;
}
.media-pages a:hover {
  background: var(--surface);
}
.media-pages a[aria-current] {
  color: white;
  background: #202226;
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
