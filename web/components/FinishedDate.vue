<script setup>
import { computed, ref, watch } from 'vue'
import { itemTitle } from '../media'
import { useLibrary } from '../useLibrary'

const ui = useLibrary()
const props = defineProps({ item: { type: Object, required: true } })
const draft = ref('')
watch(
  () => [props.item.id, props.item.finished],
  () => {
    draft.value = props.item.finished || ''
  },
  { immediate: true },
)
// The date field uses the local calendar day.
const today = computed(() => {
  const now = new Date()
  return new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
})
function save(finished) {
  const { id, edit_version } = props.item
  const change = '“' + itemTitle(props.item) + '” finished date'
  return ui.run(async () => {
    const result = await ui.api('/items/' + id + '/finished', 'PUT', { edit_version, finished })
    if (result)
      ui.changeUndo = {
        id: result.undo_id,
        message: change + (finished ? ' set to ' + finished : ' cleared'),
        label: change,
      }
  })
}
</script>
<template>
  <form class="actions" @submit.prevent="save(draft)">
    <label>Finished on <input type="date" required :max="today" v-model="draft" /></label>
    <button :disabled="ui.writing || !draft || draft === item.finished">Save date</button>
    <button v-if="item.finished" type="button" :disabled="ui.writing" @click="save(null)">
      Clear date
    </button>
    <span v-else class="caption">Unknown</span>
  </form>
</template>
<style scoped>
form {
  align-items: flex-end;
}
.caption {
  align-self: center;
}
</style>
