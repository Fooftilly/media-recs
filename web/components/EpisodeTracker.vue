<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'
const props = defineProps({ item: { type: Object, required: true } })
const ui = useLibrary()
const screen = computed(() => props.item.screen)
const seasons = computed(() => screen.value.seasons || [])
const watched = computed(() => screen.value.watched_episodes || [])
const season = ref(
  watched.value.at(-1)?.[0] ?? seasons.value.find((s) => s.number > 0)?.number ?? 1,
)
const episode = ref(1)
const current = computed(() => seasons.value.find((s) => s.number === season.value))
const seen = computed(
  () => new Set(watched.value.filter(([s]) => s === season.value).map(([, e]) => e)),
)
const options = computed(() =>
  Array.from(
    new Set([
      0,
      ...seasons.value.map((s) => s.number),
      ...watched.value.map(([s]) => s),
      season.value,
    ]),
  ).sort((a, b) => a - b),
)
const titles = ref([])
const error = ref('')
const loading = ref(false)
const validSeason = computed(
  () => Number.isInteger(season.value) && season.value >= 0 && season.value <= 9999,
)
const episodes = computed(() => {
  const names = new Map(titles.value.map((e) => [e.number, e]))
  const numbers = new Set([...seen.value, ...names.keys()])
  if (!names.size)
    for (let i = 1; i <= Math.min(current.value?.count || 0, 250); i++) numbers.add(i)
  return Array.from(numbers)
    .sort((a, b) => a - b)
    .map((number) => names.get(number) || { number })
})
let request
function reset() {
  request?.abort()
  titles.value = []
  error.value = ''
  loading.value = false
}
watch(season, reset, { flush: 'sync' })
onBeforeUnmount(reset)
async function load() {
  reset()
  request = new AbortController()
  const { signal } = request
  loading.value = true
  try {
    const rows = await ui.api(
      '/screen/episodes',
      'POST',
      {
        source_id: screen.value.source_id,
        tmdb_type: 'tv',
        locale: screen.value.locale || 'en-US',
        season: season.value,
      },
      { standalone: true, signal },
    )
    if (!signal.aborted) titles.value = rows
  } catch (e) {
    if (!signal.aborted) error.value = e.message
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
function mark(number) {
  if (!validSeason.value || !Number.isInteger(number) || number < 1 || number > 99999 || ui.writing)
    return
  ui.change('/items/' + props.item.id + '/episodes', 'PUT', {
    edit_version: props.item.edit_version,
    season: season.value,
    episode: number,
    watched: !seen.value.has(number),
  })
}
</script>
<template>
  <details class="episodes">
    <summary>Episodes · {{ watched.length }} watched</summary>
    <label v-if="seasons.length"
      >Season
      <select v-model.number="season">
        <option v-for="s in options" :key="s" :value="s">
          {{
            seasons.find((row) => row.number === s)?.name || (s === 0 ? 'Specials' : 'Season ' + s)
          }}
        </option>
      </select></label
    >
    <label v-else
      >Season number <input type="number" min="0" max="9999" v-model.number="season"
    /></label>
    <p>{{ seen.size }}{{ current?.count ? ' of ' + current.count : '' }} watched this season</p>
    <button v-if="screen.provider === 'TMDB'" :disabled="loading || !validSeason" @click="load">
      Load episode titles from TMDB
    </button>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="episode-list" v-if="episodes.length">
      <button
        v-for="e in episodes"
        :key="e.number"
        :aria-pressed="seen.has(e.number)"
        :disabled="ui.writing"
        @click="mark(e.number)"
      >
        <span
          >{{ seen.has(e.number) ? '✓ ' : '' }}Episode {{ e.number }} {{ e.name }}
          <small v-if="e.air_date">{{ e.air_date }}</small></span
        >
      </button>
    </div>
    <form v-if="!current?.count || current.count > 250" @submit.prevent="mark(episode)">
      <label
        >Episode number<input type="number" min="1" max="99999" v-model.number="episode" required
      /></label>
      <button :disabled="ui.writing || !validSeason">
        {{ seen.has(episode) ? 'Mark unwatched' : 'Mark watched' }}
      </button>
    </form>
  </details>
</template>
<style scoped>
.episodes {
  margin: 8px 0;
}
.episodes label {
  display: grid;
  gap: 4px;
  margin: 8px 0;
}
.episodes :is(input, select, button) {
  max-width: 100%;
  min-width: 0;
  white-space: normal;
}
.episode-list {
  display: flex;
  flex-wrap: wrap;
  max-height: 260px;
  overflow: auto;
  gap: 5px;
  margin: 8px 0;
}
.episode-list button[aria-pressed='true'] {
  background: var(--accent);
  color: white;
}
</style>
