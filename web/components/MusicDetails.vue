<script setup>
import { computed } from 'vue'
import { duration } from '../media'

const props = defineProps({ record: { type: Object, required: true } })
const base = 'https://musicbrainz.org/'
const label = {
  recording: 'Recording',
  'release-group': 'Album group',
  release: 'Release',
  track: 'Release track',
}
const cover = computed(() => {
  const r = props.record
  if (r.entity === 'recording') return ''
  const path = r.entity === 'release-group' ? 'release-group/' : 'release/'
  return 'https://coverartarchive.org/' + path + (r.release_id || r.mbid) + '/front-250'
})
</script>
<template>
  <div class="music-data">
    <strong>{{ record.title }}</strong>
    <p>
      <template v-for="(artist, index) in record.artists" :key="index">
        {{ index ? ' · ' : ''
        }}<a :href="base + 'artist/' + artist.mbid" target="_blank" rel="noreferrer">{{
          artist.name
        }}</a>
      </template>
    </p>
    <p v-if="record.release_id">
      <a :href="base + 'release/' + record.release_id" target="_blank" rel="noreferrer">{{
        record.album
      }}</a>
      · Disc {{ record.disc }} · Track {{ record.number }}
    </p>
    <p>
      {{
        [
          label[record.entity],
          record.year,
          record.country,
          record.format,
          record.length_ms && duration(Math.round(record.length_ms / 1000)),
          record.barcode && 'Barcode ' + record.barcode,
          record.note,
        ]
          .filter(Boolean)
          .join(' · ')
      }}
    </p>
    <small>
      <a :href="base + record.entity + '/' + record.mbid" target="_blank" rel="noreferrer"
        >MusicBrainz · {{ record.mbid }}</a
      >
      <template v-if="record.recording_id">
        ·
        <a :href="base + 'recording/' + record.recording_id" target="_blank" rel="noreferrer"
          >Recording</a
        ></template
      >
      <template v-if="record.release_group_id">
        ·
        <a
          :href="base + 'release-group/' + record.release_group_id"
          target="_blank"
          rel="noreferrer"
          >Release group</a
        ></template
      >
      <template v-if="cover">
        · <a :href="cover" target="_blank" rel="noreferrer">Check Cover Art Archive</a></template
      >
    </small>
  </div>
</template>
<style scoped>
.music-data {
  overflow-wrap: anywhere;
  margin: 10px 0;
}
.music-data p {
  margin: 4px 0;
}
</style>
