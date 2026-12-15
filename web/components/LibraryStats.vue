<script setup>
import { computed, ref, watch } from 'vue'
import { mediaLabels } from '../media'
import { useLibrary } from '../useLibrary'
import ChoiceButtons from './ChoiceButtons.vue'

const ui = useLibrary()
const breakdown = ref('channel')
const days = ref(null)
const report = ref(null)
const error = ref('')
const retry = ref(0)
const metrics = [
  ['Like rate', 'like_pct', 'liked', 'rated', 'liked among rated'],
  ['Rating coverage', 'rating_pct', 'rated', 'picks', 'rated'],
  ['Completion rate', 'watch_pct', 'watched', 'picks', 'completed'],
  ['Dismissal rate', 'dismissal_pct', 'dismissed', 'picks', 'dismissed'],
]
const totals = computed(() => report.value?.totals)
const percent = (value) => (value == null ? '—' : value + '%')
watch(
  () => [
    ui.group,
    days.value,
    breakdown.value,
    ui.refreshVersion,
    ui.info.overview_version,
    ui.info.metadata_version,
    retry.value,
  ],
  (_, __, onCleanup) => {
    const controller = new AbortController()
    const { signal } = controller
    let timer
    onCleanup(() => {
      clearTimeout(timer)
      controller.abort()
    })
    error.value = ''
    report.value = null
    const params = new URLSearchParams({ breakdown: breakdown.value })
    if (days.value) params.set('days', days.value)
    if (ui.group) params.set('group_id', ui.group)
    async function load() {
      try {
        const result = await ui.api('/insights?' + params, 'GET', undefined, {
          signal,
          standalone: true,
        })
        if (signal.aborted) return
        report.value = result
        error.value = ''
      } catch (e) {
        if (signal.aborted) return
        error.value = e.message
      }
      // Picks age out without changing library revisions. Never overlap slow reads.
      if (days.value && report.value?.totals.picks !== 0) timer = setTimeout(load, 60000)
    }
    load()
  },
  { immediate: true },
)
</script>
<template>
  <h2>Recommendation insights</h2>
  <p>
    Saved agent picks · {{ ui.topicLabel || 'All topics' }} · Based on date added. Library search
    and other filters do not apply.
  </p>
  <ChoiceButtons
    label="Period"
    show-label
    v-model="days"
    :options="[
      { id: null, label: 'All time' },
      { id: 30, label: '30 days' },
      { id: 90, label: '90 days' },
    ]"
  />
  <ChoiceButtons
    label="Compare"
    show-label
    v-model="breakdown"
    :options="['channel', 'media', 'tag', 'month']"
  />
  <p v-if="error" role="alert">{{ error }} <button @click="retry++">Retry</button></p>
  <p v-else-if="!report" role="status">Loading report…</p>
  <p v-else-if="!totals.picks">No saved agent picks in this period.</p>
  <template v-else>
    <div class="grid">
      <div v-for="[label, key, n, d, description] in metrics" :key="key" class="metric">
        {{ label }}
        <strong>{{ percent(totals[key]) }}</strong>
        <span>{{ totals[n] }} / {{ totals[d] }} {{ description }}</span>
      </div>
    </div>
    <p>
      {{ totals.favorites }} favorites · {{ totals.liked }} liked · {{ totals.neutral }} neutral ·
      {{ totals.disliked }} disliked · {{ totals.awaiting_rating }} pending and unrated<span
        v-if="totals.oldest_pending"
      >
        · oldest added {{ totals.oldest_pending.slice(0, 10) }}</span
      >.
    </p>
    <p>
      Liked across all picks · {{ percent(totals.acceptance_pct) }} ({{ totals.liked }} /
      {{ totals.picks }})
    </p>
    <h3>
      {{
        breakdown === 'month'
          ? 'Latest months · UTC'
          : breakdown === 'tag'
            ? 'Most recommended tags'
            : breakdown === 'media'
              ? 'Media types'
              : 'Most recommended channels'
      }}
    </h3>
    <p v-if="breakdown === 'tag'">
      A pick can count toward several tags. Untagged picks only count in totals.
    </p>
    <p v-if="!report.rows.length">No matching tags.</p>
    <div class="comparison" v-for="row in report.rows" :key="row.bucket">
      <div>
        <b>{{ breakdown === 'media' ? mediaLabels[row.label] : row.label }}</b> · {{ row.picks }}
        {{ row.picks === 1 ? 'pick' : 'picks' }}
        <span v-if="breakdown === 'channel' && row.channel_id !== row.label" class="channel-id">
          {{ row.channel_id || 'No channel ID' }}
        </span>
      </div>
      <div class="track"><div :style="{ width: (row.like_pct || 0) + '%' }"></div></div>
      <span
        >{{ percent(row.like_pct) }} · {{ row.liked }} likes from {{ row.rated }} ratings ·
        {{ row.favorites }} favorites</span
      >
    </div>
  </template>
  <h3>Entire library</h3>
  <p>
    {{ ui.info.stats.total }} items · {{ ui.info.stats.rated }} rated ·
    {{ ui.info.stats.favorites }} favorites · {{ ui.info.stats.in_progress }} in progress ·
    {{ ui.info.stats.watched }} completed · {{ ui.info.stats.dismissed }} dismissed
  </p>
</template>
<style scoped>
.metric {
  padding: 16px;
  border-radius: 12px;
  background: var(--surface);
  font-size: 14px;
}
.metric strong {
  display: block;
  font-size: 26px;
  letter-spacing: -0.04em;
}
.metric span,
.comparison span {
  color: var(--muted);
  font-size: 13px;
}
.comparison {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(80px, 1fr) minmax(160px, auto);
  gap: 12px;
  align-items: center;
  padding-block: 12px;
  border-bottom: 1px solid var(--line);
}
.channel-id {
  display: block;
  overflow-wrap: anywhere;
}
.track,
.track div {
  height: 7px;
  border-radius: 4px;
  background: var(--surface);
}
.track div {
  background: #116448;
}
@media (max-width: 740px) {
  .comparison {
    grid-template-columns: 1fr;
    gap: 5px;
  }
}
</style>
