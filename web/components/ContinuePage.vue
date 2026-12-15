<script setup>
import { useLibrary } from '../useLibrary'
import ChoiceButtons from './ChoiceButtons.vue'

const ui = useLibrary()
const views = [
  {
    id: 'next',
    label: 'Up next',
    help: 'Unfinished items in queue order, then other work in progress, newest added first.',
  },
  {
    id: 'queue',
    label: 'Full queue',
    help: 'All queued items in your order, including completed and dismissed items. Use Save for later in the sidebar to reorder.',
  },
  {
    id: 'revisit',
    label: 'Revisit',
    help: 'Pending items across your library, oldest added first.',
  },
  { id: 'library', label: 'All saved', help: 'Your saved library, newest added first.' },
]
</script>
<template>
  <section class="continue-page" aria-label="Continue options">
    <div class="actions">
      <ChoiceButtons label="Continue view" :options="views" v-model="ui.filters.continue_view" />
      <button @click="delete ui.filters.continue_view">Back to library</button>
    </div>
    <p>{{ views.find((v) => v.id === ui.filters.continue_view)?.help }}</p>
    <details>
      <summary>Choose from saved items</summary>
      <p>
        Use media pages, topics and Filters to narrow the list. Time limits use the full duration,
        per episode for TV. Unknown lengths are omitted when a time limit is set.
      </p>
      <p>
        Try asking your assistant “From my queue, choose a networking video up to 20 minutes long.
        Give its ID and explain why. Don’t add anything.”
      </p>
    </details>
  </section>
</template>
<style scoped>
.continue-page {
  margin: 12px 0 20px;
}
.continue-page p {
  margin: 10px 0;
  line-height: 1.5;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
</style>
