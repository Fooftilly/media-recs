<script setup>
import { useReport } from '../useReport'
const props = defineProps({ itemId: { type: Number, required: true } })
const { data, error } = useReport(() => '/similarity/' + props.itemId)
</script>
<template>
  <p v-if="error" role="alert">{{ error }}</p>
  <p v-else-if="!data">Looking for related links…</p>
  <ol v-else-if="data.items.length">
    <li v-for="r in data.items" :key="r.id">
      <a :href="r.url" target="_blank" rel="noreferrer">{{
        r.title || r.metadata.title || r.url
      }}</a>
      · {{ r.similarity.toFixed(2) }}
    </li>
  </ol>
  <p v-else>{{ data.message || 'No shared context found.' }}</p>
</template>
