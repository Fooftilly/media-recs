<script setup>
import { ref, watch } from 'vue'
import { applyPageFilters, useLibrary } from '../useLibrary'
import { useReport } from '../useReport'
import { mediaPages } from '../media'
import BlockSource from './BlockSource.vue'
import ChoiceButtons from './ChoiceButtons.vue'
const ui = useLibrary()
const kind = ref('health'),
  q = ref(''),
  rare = ref(false),
  offset = ref(0),
  creator = ref(''),
  tag = ref(''),
  target = ref('')
const options = [
  { id: 'health', label: 'Library health' },
  { id: 'tags', label: 'Tags' },
  { id: 'channels', label: 'Creators' },
  { id: 'recycle', label: 'Recycle bin' },
]
watch([kind, rare, q], () => {
  offset.value = 0
  creator.value = ''
  tag.value = ''
})
const { data, error } = useReport(() =>
  kind.value === 'recycle'
    ? '/recycle?offset=' + offset.value
    : '/organize?' +
      new URLSearchParams({
        kind: creator.value ? 'creator' : kind.value,
        q: creator.value || q.value,
        offset: offset.value,
        rare: rare.value,
        ...(kind.value === 'health' && ui.filters.media_type
          ? { media_type: ui.filters.media_type }
          : {}),
      }),
)
const issues = {
  missing: 'Missing metadata',
  duplicates: 'Possible duplicates',
  untagged: 'Untagged',
  unavailable: 'Unavailable',
}
function remove(entry) {
  if (
    confirm(
      ['delete', 'agent delete', 'merge'].includes(entry.action)
        ? 'Permanently delete ' + entry.summary + '?'
        : 'Permanently remove this undo record?',
    )
  )
    ui.changeRecycle(entry.id, 'DELETE')
}
function changeTag(drop) {
  if (!confirm((drop ? 'Remove' : 'Rename or merge') + ' “' + tag.value + '” across the library?'))
    return
  if (drop) ui.change('/tags?tag=' + encodeURIComponent(tag.value), 'DELETE')
  else ui.change('/tags/merge', 'POST', { old: tag.value, new: target.value })
  tag.value = target.value = ''
}
</script>
<template>
  <h2>Organize library</h2>
  <ChoiceButtons label="Organize" v-model="kind" :options="options" />
  <div class="actions" v-if="['channels', 'tags'].includes(kind)">
    <input v-model.trim="q" type="search" :placeholder="'Search ' + kind" maxlength="250" />
    <label v-if="kind === 'tags'"><input type="checkbox" v-model="rare" />Least used first</label>
  </div>
  <p role="alert" v-if="error">{{ error }}</p>
  <p v-else-if="!data">Loading…</p>
  <template v-else-if="kind === 'health'">
    <p>
      Entire library · {{ data.summary.total }} items · {{ data.summary.groups }} groups ·
      {{ data.summary.tags }} tags · {{ data.summary.with_metadata }} with metadata
    </p>
    <h3 v-if="ui.filters.media_type">Health checks · {{ mediaPages[ui.filters.media_type] }}</h3>
    <div class="grid">
      <button v-for="(title, k) in issues" :key="k" @click="applyPageFilters(ui, { health: k })">
        {{ title }} · {{ data.health[k] }}
      </button>
    </div>
    <p>Possible duplicates share a title. Review them before deleting.</p>
  </template>
  <template v-else-if="kind === 'recycle'">
    <p>
      Deleted items stay here until you restore or permanently delete them. Undo is also available
      for the last 50 agent edits and 50 other actions.
    </p>
    <div v-for="entry in data" :key="entry.id" class="actions row">
      <span>{{ entry.action }} · {{ entry.summary }} · {{ entry.created }} UTC</span>
      <button @click="ui.changeRecycle(entry.id, 'POST')">Undo</button>
      <button class="danger" @click="remove(entry)">
        {{
          ['delete', 'agent delete', 'merge'].includes(entry.action)
            ? 'Delete permanently'
            : 'Forget'
        }}
      </button>
    </div>
    <p v-if="!data.length">No more changes.</p>
    <button v-if="offset" @click="offset -= 50">Newer actions</button>
    <button v-if="data.length === 50" @click="offset += 50">Older actions</button>
  </template>
  <template v-else-if="creator">
    <div class="actions">
      <button @click="creator = ''">Back to creators</button
      ><button @click="applyPageFilters(ui, { creator })">Browse creator</button>
      <BlockSource
        v-if="creator.startsWith('id:')"
        kind="channel"
        :value="creator.slice(3).trim()"
      />
    </div>
    <p v-for="(n, key) in data.ratings" :key="key">{{ key }} · {{ n }}</p>
    <p v-for="row in data.history" :key="row.id">
      {{ row.title }} · {{ row.rating || 'Unrated' }} · {{ row.agent || row.source }} ·
      {{ row.created }}
    </p>
  </template>
  <template v-else>
    <template v-if="kind === 'tags'">
      <div class="actions" v-if="tag">
        <strong>{{ tag }}</strong><input
          maxlength="60"
          placeholder="New or existing tag"
          v-model.trim="target"
        /><button :disabled="!target" @click="changeTag(false)">Rename or merge</button
        ><button class="danger" @click="changeTag(true)">Remove everywhere</button
        ><button @click="applyPageFilters(ui, { tag })">Browse tag</button>
      </div>
      <div v-for="row in data" :key="row.name" class="actions row">
        <button
          :aria-pressed="tag === row.name"
          @click="
            () => {
              tag = row.name
              target = ''
            }
          "
        >
          {{ row.name }} · {{ row.uses }}
        </button>
        <span v-if="row.similar.length">Similar</span
        ><button
          v-for="other in row.similar"
          :key="other"
          @click="
            () => {
              tag = row.name
              target = other
            }
          "
        >
          {{ other }}
        </button>
      </div>
    </template>
    <template v-else>
      <div v-for="row in data" :key="row.creator" class="actions row">
        <button @click="creator = row.creator">{{ row.name }}</button><span
          >{{ row.creator }} · {{ row.links }} links · {{ row.liked }} liked of
          {{ row.rated }} rated · {{ row.recommended }} recommended</span
        >
      </div>
    </template>
    <div class="actions">
      <button :disabled="!offset" @click="offset -= kind === 'tags' ? 40 : 30">Previous</button
      ><button :disabled="data.length < (kind === 'tags' ? 40 : 30)" @click="offset += data.length">
        Next
      </button>
    </div>
  </template>
</template>
<style scoped>
.row {
  padding: 0.45rem 0;
  border-bottom: 1px solid #8295a32b;
  overflow-wrap: anywhere;
}
.row span {
  flex: 1;
  min-width: 10rem;
}
</style>
