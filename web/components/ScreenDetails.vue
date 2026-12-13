<script setup>
import { computed } from 'vue'
const props = defineProps({ record: { type: Object, required: true } })
const tv = computed(() => props.record.provider === 'TVmaze')
const fields = computed(() => {
  const m = props.record
  return [
    ['Title', m.title],
    [tv.value ? 'Premiere year' : 'Release year', m.year],
    ['Director', m.director],
    ['Genres', m.genres],
    ['Network', m.network],
    ['Series status', m.series_status],
    [tv.value ? 'Episode length' : 'Runtime', m.runtime_minutes && m.runtime_minutes + ' min'],
    ['Country', m.country],
    ['Language', m.language],
  ].filter(([, value]) => value)
})
</script>
<template>
  <div class="screen-details">
    <dl>
      <template v-for="[key, value] in fields" :key="key"
        ><dt>{{ key }}</dt>
        <dd>{{ value }}</dd></template
      >
    </dl>
    <p v-if="record.overview">{{ record.overview }}</p>
    <small v-if="tv"
      >Adapted from
      <a :href="'https://www.tvmaze.com/shows/' + record.source_id" target="_blank" rel="noreferrer"
        >TVmaze</a
      >
      ·
      <a href="https://creativecommons.org/licenses/by-sa/4.0/" target="_blank" rel="noreferrer"
        >CC BY-SA</a
      ></small
    >
    <small v-else
      >Source ·
      <a
        :href="'https://www.wikidata.org/wiki/' + record.source_id"
        target="_blank"
        rel="noreferrer"
        >Wikidata</a
      ></small
    >
  </div>
</template>
<style scoped>
.screen-details {
  overflow-wrap: anywhere;
  margin: 8px 0;
}
dl {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 4px 12px;
  font-size: 14px;
}
dt {
  color: #626570;
}
dd {
  margin: 0;
}
</style>
