<script setup>
import { useLibrary, options, ratings } from '../useLibrary'
import { ref, computed, toRefs } from 'vue'
const ui = useLibrary()
const { info, sort, size, checked, pages } = toRefs(ui)
const operation = ref('rate'),
  bulkValue = ref('')
const current = computed(() => ui.info.page)
const groups = computed(() => ui.info.groups)
function togglePage(on) {
  if (!ui.pageReady) return
  for (const item of ui.info.items) ui.toggle(item, on)
}
function bulk() {
  if (!ui.pageReady) return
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
    <label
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
    <select v-model="sort" aria-label="Sort">
      <option>Newest</option>
      <option>Oldest</option>
      <option>Title</option>
      <option>Published</option>
      <option>Channel</option>
    </select>
    <select v-model.number="size" aria-label="Page size">
      <option v-for="n in [10, 25, 50, 100]" :key="n">{{ n }}</option>
    </select>
    <button :disabled="!ui.pageReady || current <= 1" @click="ui.goToPage(current - 1)">
      Previous
    </button>
    <span v-if="ui.pageReady">{{ current }} / {{ pages }} · {{ info.total }} results</span>
    <button :disabled="!ui.pageReady || current >= pages" @click="ui.goToPage(current + 1)">
      Next
    </button>
  </div>
  <form class="toolbar panel" v-if="checked.length" @submit.prevent="bulk">
    <select aria-label="Bulk action" v-model="operation" @change="bulkValue = ''">
      <option v-for="op in ['rate', 'status', 'tag', 'group', 'refresh', 'delete']" :key="op">
        {{ op }}
      </option>
    </select>
    <select v-if="operation === 'rate'" v-model="bulkValue" aria-label="Bulk rating">
      <option value="">Unrated</option>
      <option v-for="r in ratings" :key="r.id">{{ r.id }}</option>
    </select>
    <select v-if="operation === 'status'" required v-model="bulkValue" aria-label="Bulk status">
      <option v-for="s in options.status" :key="s">{{ s }}</option>
    </select>
    <input
      v-if="operation === 'tag'"
      required
      v-model="bulkValue"
      placeholder="Comma-separated tags"
    />
    <select v-if="operation === 'group'" required v-model="bulkValue" aria-label="Bulk group">
      <option v-for="g in groups" :key="g.id" :value="g.id">{{ g.name }}</option>
    </select>
    <button :disabled="!ui.pageReady" :class="operation === 'delete' ? 'danger' : 'primary'">
      Apply to {{ checked.length }}
    </button>
  </form>
</template>
