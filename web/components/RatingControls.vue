<script setup>
import { useLibrary, options, ratings } from '../useLibrary'
const ui = useLibrary()
defineProps({ item: { type: Object, required: true } })
function rate(item, id) {
  ui.run(() =>
    ui.api('/items/' + item.id, 'PATCH', {
      edit_version: item.edit_version,
      rating: item.rating === id ? null : id,
    }),
  )
}
function setStatus(item, event) {
  const value = event.target.value
  event.target.value = item.status
  return ui.change('/bulk', 'POST', {
    ids: [item.id],
    versions: { [item.id]: item.edit_version },
    action: 'status',
    value,
  })
}
</script>
<template>
  <button
    v-for="r in ratings"
    :key="r.id"
    :class="r.id"
    :aria-pressed="item.rating === r.id"
    @click="rate(item, r.id)"
  >
    {{ r.label }}
  </button>
  <select :value="item.status" @change="setStatus(item, $event)" :aria-label="'Status ' + item.id">
    <option v-for="s in options.status" :key="s">{{ s }}</option>
  </select>
</template>
