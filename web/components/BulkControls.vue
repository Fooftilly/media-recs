<script setup>
import { useLibrary, options, ratings } from '../useLibrary'
import ChoiceButtons from './ChoiceButtons.vue'
import { ref, computed, toRefs, watch } from 'vue'
const ui = useLibrary()
const { info, sort, checked } = toRefs(ui)
const operation = ref('rate'),
  bulkValue = ref('')
const groups = computed(() => ui.info.groups)
watch(operation, () => {
  bulkValue.value = ''
})
watch(
  () => checked.value.length,
  (count) => {
    if (!count) {
      operation.value = 'rate'
      bulkValue.value = ''
    }
  },
)
const valid = computed(() => {
  if (operation.value === 'group') return groups.value.some((g) => g.id === bulkValue.value)
  if (operation.value === 'status') return options.status.includes(bulkValue.value)
  if (operation.value === 'tag') return /[^,\s]/.test(bulkValue.value)
  return true
})
function togglePage(on) {
  if (!ui.pageReady) return
  for (const item of ui.info.items) ui.toggle(item, on)
}
function bulk() {
  if (!ui.pageReady || !valid.value || !ui.checked.length) return
  const action = operation.value
  if (
    action === 'delete' &&
    !confirm(
      'Permanently delete all ' +
        ui.checked.length +
        ' selected links, including selections on other pages?',
    )
  )
    return
  const body = { ids: ui.checked, versions: ui.versions, action, value: String(bulkValue.value) }
  if (action === 'tag')
    body.tags = bulkValue.value
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean)
  if (action === 'group') body.group_id = Number(bulkValue.value)
  ui.run(async () => {
    await ui.api('/bulk', 'POST', body)
    ui.clearSelection()
    ui.notice = 'Selection updated'
  })
}
</script>
<template>
  <div class="toolbar" v-if="info.total || info.stats.total || checked.length">
    <ChoiceButtons
      label="Sort"
      v-model="sort"
      :options="['Newest', 'Oldest', 'Title', 'Published', 'Channel']"
    />
    <label class="select-page"
      ><input
        type="checkbox"
        :disabled="!ui.pageReady"
        :checked="
          ui.pageReady && info.items.length > 0 && info.items.every((i) => checked.includes(i.id))
        "
        @change="togglePage($event.target.checked)"
      />
      Select page</label
    >
    <button v-if="checked.length" @click="ui.clearSelection()">Clear {{ checked.length }}</button>
  </div>
  <form class="panel bulk" v-if="checked.length" @submit.prevent="bulk">
    <ChoiceButtons
      label="Bulk action"
      v-model="operation"
      :options="['rate', 'status', 'tag', 'group', 'refresh', 'delete']"
    />
    <ChoiceButtons
      v-if="operation === 'rate'"
      label="Bulk rating"
      v-model="bulkValue"
      :options="[{ id: '', label: 'Unrated' }, ...ratings]"
    />
    <ChoiceButtons
      v-if="operation === 'status'"
      label="Bulk status"
      v-model="bulkValue"
      :options="options.status"
    />
    <input
      v-if="operation === 'tag'"
      required
      v-model="bulkValue"
      placeholder="Comma-separated tags"
    />
    <template v-if="operation === 'group'">
      <ChoiceButtons
        class="scroll-choices"
        label="Bulk group"
        v-model="bulkValue"
        :options="groups.map((g) => ({ id: g.id, label: g.name }))"
      />
      <p v-if="!groups.length">Create a group first.</p>
    </template>
    <button
      :disabled="!ui.pageReady || !valid"
      :class="operation === 'delete' ? 'danger' : 'primary'"
    >
      Apply to {{ checked.length }}
    </button>
  </form>
</template>
