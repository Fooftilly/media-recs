<script setup>
import { ref } from 'vue'
import { useCatalog } from '../useCatalog'
import MusicDetails from './MusicDetails.vue'
import ChoiceButtons from './ChoiceButtons.vue'

const props = defineProps({ enabled: Boolean })
const identity = defineModel({ required: true })
const title = defineModel('title')
const creator = defineModel('creator')
const year = defineModel('year')
const query = ref(''),
  artist = ref('')
const units = { 'release-group': 'album', release: 'release', recording: 'track', track: 'track' }
const entity = ref('recording')
const release = ref(null)
const { results, loading, error, page, picker, lookup, reset, suggest } = useCatalog(
  [query, artist, entity, () => props.enabled],
  title,
  creator,
  year,
)
function openPicker() {
  if (picker.value.open) return
  if (!query.value) query.value = title.value
  if (!artist.value) artist.value = creator.value
  if (!results.value)
    entity.value =
      { album: 'release-group', release: 'release' }[identity.value.unit] || 'recording'
}
function search(n = 1) {
  if (!query.value.trim() && !artist.value.trim()) return
  release.value = null
  lookup('/music/search', {
    entity: entity.value,
    title: query.value,
    artist: artist.value,
    page: n,
  })
}
function tracks(record) {
  release.value = { record, page: page.value }
  lookup('/music/tracks', { release_id: record.mbid })
}
function choose(music) {
  const draft = identity.value
  if (music) {
    suggest({ ...music, authors: [music.artists[0].name] })
    identity.value = {
      ...draft,
      music,
      unit: units[music.entity],
      musicbrainz: music.entity + '/' + music.mbid,
    }
  } else identity.value = { ...draft, music: null }
  reset()
  release.value = null
  if (picker.value) picker.value.open = false
}
</script>
<template>
  <section class="music">
    <template v-if="identity.music">
      <MusicDetails :record="identity.music" />
      <button type="button" @click="choose(null)">Remove music match</button>
      <p>
        Removal keeps the identifier, unit, source links and library fields. Check these before
        changing versions.
      </p>
    </template>
    <details ref="picker" v-if="enabled">
      <summary @click="openPicker">Find music on MusicBrainz</summary>
      <p>
        Search sends the title and artist. Viewing tracks sends a release ID. Both work while
        automatic requests are off. Saved covers load from Cover Art Archive only when automatic
        requests are on.
      </p>
      <ChoiceButtons
        label="Search for"
        show-label
        v-model="entity"
        :options="[
          { id: 'recording', label: 'Recording' },
          { id: 'release-group', label: 'Album group' },
          { id: 'release', label: 'Specific release' },
        ]"
      />
      <p>
        For a remaster, search for the specific release by album title and view its tracks. A
        recording can appear on many releases.
      </p>
      <label
        >Music title<input v-model.trim="query" maxlength="250" @keydown.enter.prevent="search()"
      /></label>
      <label
        >Music artist<input v-model.trim="artist" maxlength="200" @keydown.enter.prevent="search()"
      /></label>
      <button
        type="button"
        :disabled="loading || !(query.trim() || artist.trim())"
        @click="search()"
      >
        Search MusicBrainz
      </button>
      <p v-if="loading" role="status">Checking MusicBrainz…</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <template v-if="results">
        <template v-if="release">
          <button type="button" @click="search(release.page)">Back to releases</button>
          <p>{{ release.record.title }} · Choose a track</p>
        </template>
        <p v-if="!results.matches.length" role="status">
          No usable matches. Try different terms or enter the details manually.
        </p>
        <p v-else>
          Check the artist, year and ID. Selecting a match sets the unit and replaces the
          MusicBrainz ID in this draft.
        </p>
        <div class="result" v-for="music in results.matches" :key="music.mbid">
          <MusicDetails :record="music" />
          <button type="button" @click="choose(music)">
            Use {{ units[music.entity] }} · {{ music.title }}
          </button>
          <button v-if="music.entity === 'release'" type="button" @click="tracks(music)">
            View tracks · {{ music.title }}
          </button>
        </div>
        <p v-if="results.limited">Showing the first 100 tracks. Enter other tracks manually.</p>
        <button v-if="page > 1" type="button" @click="search(page - 1)">Previous matches</button>
        <button v-if="results.more" type="button" @click="search(page + 1)">More matches</button>
      </template>
    </details>
  </section>
</template>
<style scoped>
.music {
  margin: 12px 0;
  border-block: 1px solid var(--line);
  padding: 12px 0;
  overflow-wrap: anywhere;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
.result {
  border-top: 1px solid var(--line);
  padding: 12px 0;
}
button {
  white-space: normal;
  min-height: 40px;
  max-width: 100%;
  overflow-wrap: anywhere;
}
</style>
