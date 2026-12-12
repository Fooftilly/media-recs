<script setup>
import { computed } from 'vue'
import { ChevronDown, RefreshCw, Pencil, Captions } from '@lucide/vue'
import BlockSource from './BlockSource.vue'
import { useLibrary } from '../useLibrary'
const ui = useLibrary()
const props = defineProps({ item: { type: Object, required: true } })
const { show } = ui
const details = computed(() => {
  const { metadata: m, youtube_id: video } = props.item
  return [
    ['Title', m.title],
    ['Channel', m.channel],
    ['Channel ID', m.channel_id],
    [video ? 'Uploader' : 'Author', m.author],
    ['Uploader ID', m.uploader_id],
    ['Published', m.published],
    ['Language', m.language],
    ['Duration', m.duration_seconds == null ? null : m.duration_seconds + ' seconds'],
    ['Views', m.view_count],
    ['Likes', m.like_count],
    ['Comments', m.comment_count],
    ['Subscribers', m.channel_follower_count],
    ['Visibility', m.availability?.replaceAll('_', ' ')],
    ['Live status', m.live_status?.replaceAll('_', ' ')],
    ['License', m.license],
    ['Categories', m.categories?.join(' · ')],
    ['Publisher tags', m.tags?.join(', ')],
  ].filter(([, value]) => value != null && value !== '')
})
async function readTranscript(item) {
  await ui.run(async () => {
    const { text } = await ui.api('/items/' + item.id + '/transcript')
    show('transcript', item, text)
  })
}
function refreshMetadata(item) {
  ui.run(async () => {
    await ui.api('/items/' + item.id + '/refresh', 'POST')
    ui.notice = 'Metadata refresh queued'
  })
}
</script>
<template>
  <details class="metadata">
    <summary>
      <ChevronDown /> Metadata
      <span class="state" :class="item.metadata_status">{{
        ui.info.active === item.id ? 'Fetching' : item.metadata_status
      }}</span>
    </summary>
    <div class="actions">
      <button @click="show('edit', item)"><Pencil />Edit title and metadata</button>
      <button v-if="item.url" @click="refreshMetadata(item)"><RefreshCw />Refresh metadata</button>
      <button v-if="item.youtube_id" @click="readTranscript(item)"><Captions />Transcript</button>
      <BlockSource
        v-if="item.youtube_id"
        kind="channel"
        :value="item.metadata.channel_id?.trim()"
      />
      <small v-else-if="item.excluded === 'Excluded site'">Blocked in Preferences</small>
      <BlockSource v-else-if="item.site" kind="site" :value="item.site" />
      <small v-else-if="item.url">Site blocking requires a full domain or IP address.</small>
    </div>
    <p v-if="item.metadata_status === 'manual'">
      {{
        item.url
          ? 'This recommendation only fetches metadata on request.'
          : 'Saved without a link. Edit details to add information.'
      }}
    </p>
    <p v-if="item.failure" class="blocked">{{ item.failure }}</p>
    <p
      v-if="
        item.metadata_status === 'queued' &&
        !ui.info.settings.automatic &&
        ui.info.active !== item.id
      "
    >
      Automatic lookups are off. Refresh to request details now.
    </p>
    <p v-if="item.metadata_status === 'failed' && !item.automatic_metadata">
      Select Refresh metadata or Retry failed lookups to try again.
    </p>
    <p v-else-if="item.metadata_status === 'failed' && ui.info.settings.automatic">
      A retry is scheduled.
    </p>
    <p v-if="item.metadata_status === 'unavailable'">
      Source unavailable. Previous details are retained.
    </p>
    <dl>
      <template v-for="[label, value] of details" :key="label">
        <dt>{{ label }}</dt>
        <dd>{{ value.toLocaleString() }}</dd>
      </template>
    </dl>
    <p class="description" v-if="item.metadata.description">{{ item.metadata.description }}</p>
    <p>
      {{ item.source === 'agent' ? item.agent || 'Agent pick' : 'Your entry' }} ·
      {{ item.created }} UTC
    </p>
    <p v-if="item.refreshed_at">
      Last updated · {{ new Date(item.refreshed_at * 1000).toLocaleString() }}
    </p>
  </details>
</template>
