<script setup>
import { computed } from 'vue'
import { mediaLabels } from '../media'
import { useLibrary } from '../useLibrary'
import { useReport } from '../useReport'

const props = defineProps({ days: { type: Number, default: null } })
const ui = useLibrary()
const { data, error } = useReport(
  () => {
    const params = new URLSearchParams()
    if (props.days) params.set('days', props.days)
    if (ui.group) params.set('group_id', ui.group)
    return '/insights/library?' + params
  },
  { retainOnRefresh: true },
)
const sections = computed(() =>
  [
    {
      title: 'Media types',
      rows: data.value.media.map((row) => ({ ...row, label: mediaLabels[row.bucket] })),
      key: 'items',
    },
    { title: 'Added by month · UTC', rows: data.value.months, key: 'items' },
    { title: 'Finished by month', rows: data.value.finished, key: 'items' },
    { title: 'Most liked creators', rows: data.value.creators, key: 'liked' },
    { title: 'Most liked tags', rows: data.value.tags, key: 'liked' },
  ].map((section) => ({
    ...section,
    top: Math.max(1, ...section.rows.map((r) => r[section.key])),
  })),
)
</script>
<template>
  <section class="owner-stats" aria-label="Your library">
    <h2>Your library</h2>
    <p>
      Everything you saved, including agent picks · {{ ui.topicLabel || 'All topics' }} · Based on
      date added, except the finished months. Library search and other filters do not apply.
    </p>
    <p v-if="error" role="alert">{{ error }} <button @click="ui.refreshVersion++">Retry</button></p>
    <p v-else-if="!data" role="status">Loading your library…</p>
    <p v-else-if="!data.totals.items">Nothing was added in this period.</p>
    <template v-else>
      <p>
        <strong>{{ data.totals.items }} {{ data.totals.items === 1 ? 'item' : 'items' }}</strong> ·
        {{ data.totals.added_by_owner }} added by you
      </p>
      <p>
        Ratings · {{ data.totals.liked }} liked · {{ data.totals.neutral }} neutral ·
        {{ data.totals.disliked }} disliked · {{ data.totals.unrated }} unrated ·
        {{ data.totals.favorites }} favorites
      </p>
      <p>
        Status · {{ data.totals.pending }} pending · {{ data.totals.in_progress }} in progress ·
        {{ data.totals.completed }} completed · {{ data.totals.dismissed }} dismissed
      </p>
      <div class="sections">
        <div v-for="{ title, rows, key, top } in sections" :key="title">
          <h3>{{ title }}</h3>
          <p v-if="!rows.length">
            {{ key === 'liked' ? 'No liked items yet.' : 'No finished dates in this period.' }}
          </p>
          <ul v-else>
            <li v-for="row in rows" :key="row.bucket">
              <span class="label">{{ row.label }}</span>
              <span class="count">{{
                key === 'liked' ? row.liked + ' of ' + row.items : row.items
              }}</span>
              <span class="track" aria-hidden="true"
                ><span :style="{ width: (100 * row[key]) / top + '%' }"></span
              ></span>
            </li>
          </ul>
        </div>
      </div>
    </template>
  </section>
</template>
<style scoped>
.owner-stats {
  padding-top: 12px;
  padding-bottom: 20px;
  margin-bottom: 24px;
  border-bottom: 1px solid var(--line);
}
.sections {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr));
  gap: 0 32px;
}
h3 {
  font-size: 16px;
}
ul {
  margin: 10px 0 0;
  padding: 0;
  list-style: none;
}
li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 2px 12px;
  padding: 5px 0;
  font-size: 14px;
}
.count {
  color: var(--muted);
  font-size: 13px;
}
.track {
  grid-column: 1/-1;
  height: 6px;
  border-radius: 3px;
  background: var(--surface);
}
.track span {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: var(--good);
}
</style>
