<script setup>
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { useLibrary } from '../useLibrary'
import ChoiceButtons from './ChoiceButtons.vue'
const ui = useLibrary()
function move(page) {
  ui.goToPage(page)
  window.scrollTo(0, 0)
}
</script>
<template>
  <nav class="pager" aria-label="Pagination">
    <ChoiceButtons label="Page size" show-label v-model="ui.size" :options="[10, 25, 50, 100]" />
    <div class="actions">
      <button :disabled="!ui.pageReady || ui.page <= 1" @click="move(ui.page - 1)">
        <ChevronLeft />Previous
      </button>
      <span v-if="ui.pageReady">{{ ui.page }} / {{ ui.pages }} · {{ ui.info.total }} results</span>
      <button :disabled="!ui.pageReady || ui.page >= ui.pages" @click="move(ui.page + 1)">
        Next<ChevronRight />
      </button>
    </div>
  </nav>
</template>
