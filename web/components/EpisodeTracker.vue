<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { catalog, progress } from '../episodeProgress'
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
const manualSeason = ref(false)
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
const loaded = ref(new Map())
const titles = computed(() => loaded.value.get(season.value))
const tracking = computed(() => progress(screen.value, loaded.value))
const next = computed(() => tracking.value.next)
const earlier = ref(false)
const plan = ref(null)
const confirmed = ref(false)
const singleEntry = computed(
  () =>
    !current.value?.count ||
    current.value.count > 250 ||
    titles.value ||
    episode.value > current.value.count,
)
const validEpisode = computed(
  () => Number.isInteger(episode.value) && episode.value >= 1 && episode.value <= 99999,
)
function clearPreview() {
  plan.value = null
  confirmed.value = false
}
function preview(whole) {
  if (ui.writing || loading.value || !validSeason.value || (!whole && !validEpisode.value)) return
  clearPreview()
  const result = tracking.value.preview(
    season.value,
    whole ? null : episode.value,
    !whole && earlier.value,
  )
  plan.value = {
    ...result,
    edit_version: props.item.edit_version,
    provider: screen.value.provider,
    source_id: screen.value.source_id,
  }
}
function apply() {
  const batch = plan.value
  if (!batch?.pairs || (batch.confirmNumbers && !confirmed.value) || ui.writing) return
  const id = props.item.id
  return ui.run(async () => {
    const result = await ui.api('/items/' + id + '/episodes/bulk', 'PUT', {
      edit_version: batch.edit_version,
      provider: batch.provider,
      source_id: batch.source_id,
      episodes: batch.pairs,
    })
    clearPreview()
    ui.progressUndo = {
      id: result.undo_id,
      label: 'episode progress',
      message: result.added + (result.added === 1 ? ' episode' : ' episodes') + ' marked watched',
    }
  })
}
watch([episode, earlier], clearPreview, { flush: 'sync' })

const error = ref('')
const loading = ref(false)
const validSeason = computed(
  () => Number.isInteger(season.value) && season.value >= 0 && season.value <= 9999,
)
const episodes = computed(() => {
  const names = new Map((titles.value || []).map((e) => [e.number, e]))
  const numbers = new Set([...seen.value, ...names.keys()])
  if (!titles.value)
    for (let i = 1; i <= Math.min(current.value?.count || 0, 250); i++) numbers.add(i)
  return Array.from(numbers)
    .sort((a, b) => a - b)
    .map((number) => names.get(number) || { number })
})
let request
function reset() {
  request?.abort()
  clearPreview()
  error.value = ''
  loading.value = false
}
watch(
  season,
  () => {
    reset()
    earlier.value = false
    episode.value = 1
  },
  { flush: 'sync' },
)
watch(() => props.item.edit_version, reset, { flush: 'sync' })
watch(
  () =>
    JSON.stringify([
      screen.value.provider,
      screen.value.source_id,
      screen.value.locale,
      seasons.value,
    ]),
  () => {
    reset()
    loaded.value.clear()
  },
  { flush: 'sync' },
)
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
    if (!signal.aborted) loaded.value.set(season.value, catalog(rows))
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
    <p v-if="next">
      Next unwatched · S{{ next.season }} E{{ next.episode }}
      <small v-if="next.estimated">Estimated from the saved count. Air date unknown.</small>
      <small v-if="next.partial">Earlier listings may be incomplete or unaired.</small>
      <button v-if="next.season !== season" @click="season = next.season">
        Go to season {{ next.season }}
      </button>
    </p>
    <p v-else>No more known regular episodes. Check for missing seasons or new releases.</p>
    <label v-if="seasons.length && !manualSeason"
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
    <button v-if="seasons.length" @click="manualSeason = !manualSeason">
      {{ manualSeason ? 'Show saved seasons' : 'Enter another season' }}
    </button>
    <p>{{ seen.size }}{{ current?.count ? ' of ' + current.count : '' }} watched this season</p>
    <button v-if="screen.provider === 'TMDB'" :disabled="loading || !validSeason" @click="load">
      Load episode titles from TMDB
    </button>
    <p v-if="titles">
      TMDB lists up to 1,000 entries here. Bulk actions use only unique listed numbers dated before
      today (UTC). Missing, undated and upcoming episodes are skipped. Use individual controls for
      exceptions.
    </p>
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
    <form @submit.prevent="singleEntry ? mark(episode) : preview(false)">
      <label
        >Episode number<input type="number" min="1" max="99999" v-model.number="episode" required
      /></label>
      <button v-if="singleEntry" :disabled="ui.writing || !validSeason || !validEpisode">
        {{ seen.has(episode) ? 'Mark unwatched' : 'Mark watched' }}
      </button>
    </form>
    <div class="actions">
      <button
        :disabled="ui.writing || loading || !validSeason || !(current?.count || titles?.length)"
        @click="preview(true)"
      >
        Preview season
      </button>
      <button
        :disabled="ui.writing || loading || !validSeason || !validEpisode"
        @click="preview(false)"
      >
        Preview through episode {{ episode }}
      </button>
    </div>
    <label v-if="validSeason && season > 1" class="confirm"
      ><input type="checkbox" v-model="earlier" />Include earlier seasons through this episode (no
      specials)</label
    >
    <p v-if="season === 0">Specials are tracked separately from regular seasons.</p>
    <section v-if="plan" aria-label="Episode preview">
      <p v-if="plan.error" role="alert">{{ plan.error }}</p>
      <template v-else>
        <strong role="status"
          >{{ plan.pairs.length }} new
          {{ plan.pairs.length === 1 ? 'episode' : 'episodes' }}</strong
        >
        <div class="ranges">
          <span v-for="r of plan.ranges" :key="r.season + '-' + r.start"
            >S{{ r.season }} E{{ r.start
            }}<template v-if="r.end !== r.start">–{{ r.end }}</template></span
          >
        </div>
        <p v-if="plan.partial">
          Only listed, aired episodes are included from loaded seasons. Check for gaps.
        </p>
        <label v-if="plan.confirmNumbers" class="confirm">
          <input type="checkbox" v-model="confirmed" />
          Some seasons only have numbers. I confirm every episode shown here has aired and I watched
          it.
        </label>
        <button
          class="primary"
          :disabled="ui.writing || (plan.confirmNumbers && !confirmed)"
          @click="apply"
        >
          Mark {{ plan.pairs.length }} watched
        </button>
      </template>
      <button @click="clearPreview">Cancel preview</button>
    </section>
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
.episodes small {
  display: block;
}
.episodes .confirm {
  grid-template-columns: auto 1fr;
  align-items: start;
  gap: 8px;
}
.episodes section {
  margin-top: 10px;
  padding: 12px;
  background: var(--surface);
  border-radius: 12px;
}
.ranges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  max-height: 10rem;
  overflow: auto;
  margin: 10px 0;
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
