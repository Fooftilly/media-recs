<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { itemTitle } from '../media'
import { useLibrary } from '../useLibrary'
import { useReport } from '../useReport'
import LibraryItem from './LibraryItem.vue'

const props = defineProps({ id: { type: String, required: true } })
const ui = useLibrary()
const back = ref(null)
const { data, error, loading } = useReport(() => '/items/' + props.id, { retainOnRefresh: true })
watch(
  loading,
  (busy) => {
    if (busy) ui.focus?.capture()
    else nextTick(ui.focus?.restore)
  },
  { flush: 'sync' },
)
watch(data, (item) => {
  ui.detailTitle = item ? itemTitle(item) : ''
})
onBeforeUnmount(() => {
  ui.detailTitle = ''
})
onMounted(() => back.value.focus({ preventScroll: true }))
</script>
<template>
  <button ref="back" @click="ui.returnToLibrary()">Back to library</button>
  <p v-if="error" role="alert">{{ error }}</p>
  <p v-else-if="!data" role="status">Loading item…</p>
  <div v-else class="feed list detail" :inert="loading" :aria-busy="loading">
    <LibraryItem :item="data" detail />
  </div>
</template>
<style scoped>
.detail {
  max-width: 1040px;
  margin: 24px auto;
}
</style>
