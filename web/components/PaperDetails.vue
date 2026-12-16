<script setup>
import { computed } from 'vue'
const props = defineProps({ record: { type: Object, required: true } })
const url = computed(
  () => 'https://doi.org/' + props.record.doi.split('/').map(encodeURIComponent).join('/'),
)
</script>
<template>
  <div class="paper-data">
    <strong>{{ record.title }}</strong>
    <p v-if="record.authors?.length">{{ record.authors.join(', ') }}</p>
    <p>
      {{
        [
          record.publication,
          record.published,
          record.article_type,
          record.publisher,
          record.language,
        ]
          .filter(Boolean)
          .join(' · ')
      }}
    </p>
    <small
      >Crossref · <a :href="url" target="_blank" rel="noreferrer">{{ record.doi }}</a></small
    >
    <details v-if="record.abstract">
      <summary>Abstract</summary>
      <p>{{ record.abstract }}</p>
    </details>
  </div>
</template>
<style scoped>
.paper-data {
  overflow-wrap: anywhere;
  margin: 10px 0;
}
.paper-data p {
  margin: 4px 0;
}
</style>
