<script setup>
import { ref } from 'vue'
import { useLibrary } from '../useLibrary'
import MergeReview from './MergeReview.vue'
const props = defineProps({ item: Object })
const ui = useLibrary()
const number = ref(''),
  other = ref(null)
function done() {
  other.value = null
  number.value = ''
}
function detach() {
  const item = props.item
  if (
    confirm(
      'Remove the original page and clear its fetched metadata? Your corrections and feedback stay with the work.',
    )
  )
    ui.change('/items/' + item.id + '/original?edit_version=' + item.edit_version, 'DELETE')
}
</script>
<template>
  <details class="sources">
    <summary>Sources and duplicates · #{{ item.id }}</summary>
    <div v-if="item.url">
      <a :href="item.url" target="_blank" rel="noopener noreferrer">Original · {{ item.url }}</a>
      <button v-if="item.kind === 'page' && item.source === 'owner' && item.title" @click="detach">
        Remove original page
      </button>
    </div>
    <p v-for="source in item.identity.sources" :key="source.url">
      <a :href="source.url" target="_blank" rel="noopener noreferrer"
        >{{ source.role.replace('_', ' ') }} · {{ source.url }}</a
      >
      {{ source.url === item.primary_url ? ' · Primary' : '' }}
    </p>
    <p v-for="(value, key) in item.identity" :key="key">
      <template v-if="key !== 'sources' && key !== 'book' && key !== 'paper'"
        >{{ key.replaceAll('_', ' ') }} · {{ value }}</template
      >
    </p>
    <button @click="ui.show('edit', item)">Edit identity and sources</button>
    <p>
      Review possible duplicates from Organize → Library health. Use the number from the other
      item's detail page.
    </p>
    <form class="actions" @submit.prevent="other = number">
      <label
        >Other item number<input
          type="number"
          min="1"
          required
          v-model.number="number"
          @input="other = null"
      /></label>
      <button :disabled="!number || number === item.id">Review merge</button>
    </form>
    <MergeReview v-if="other" :key="other" :item="item.id" :other="other" @done="done" />
  </details>
</template>
<style scoped>
.sources {
  margin: 10px 0;
  overflow-wrap: anywhere;
}
summary {
  font-weight: 600;
  cursor: pointer;
}
input {
  width: 100%;
  max-width: 12rem;
}
</style>
