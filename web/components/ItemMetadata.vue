<script setup>
import { computed } from 'vue'
import { ChevronDown, RefreshCw, Pencil, Captions } from '@lucide/vue'
import MusicDetails from './MusicDetails.vue'
import PaperDetails from './PaperDetails.vue'
import BookDetails from './BookDetails.vue'
import ScreenDetails from './ScreenDetails.vue'
import { isScreen, publisherFields } from '../media'
import BlockSource from './BlockSource.vue'
import { useLibrary } from '../useLibrary'
const ui = useLibrary()
const props = defineProps({ item: { type: Object, required: true } })
const { show } = ui
const details = computed(() => {
  const { metadata: m, youtube_id: video } = props.item
  return [
    ['Title', m.title],
    ...publisherFields(props.item).map(([key, label]) => [label, m[key]]),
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
      <span
        v-if="
          isScreen(item.media_type) ||
          item.identity?.music ||
          item.identity?.book ||
          item.identity?.paper
        "
        class="state"
        >{{
          item.screen?.provider ||
          item.identity?.music?.provider ||
          item.identity?.book?.provider ||
          item.identity?.paper?.provider ||
          'Manual'
        }}</span
      >
      <span v-else class="state" :class="item.metadata_status">{{
        ui.info.active === item.id ? 'Fetching' : item.metadata_status
      }}</span>
    </summary>
    <MusicDetails v-if="item.identity?.music" :record="item.identity.music" />
    <PaperDetails v-if="item.identity?.paper" :record="item.identity.paper" />
    <BookDetails v-if="item.identity?.book" :record="item.identity.book" />
    <ScreenDetails v-if="item.screen" :record="item.screen" />
    <template v-else-if="isScreen(item.media_type)">
      <p>Edit details to look up this title.</p>
      <dl v-if="!item.url">
        <template v-if="item.metadata.language"
          ><dt>Language</dt>
          <dd>{{ item.metadata.language }}</dd></template
        >
        <template v-if="item.metadata.duration_seconds != null"
          ><dt>Runtime</dt>
          <dd>{{ item.metadata.duration_seconds }} seconds</dd></template
        >
      </dl>
    </template>
    <div class="actions">
      <button @click="show('edit', item)"><Pencil />Edit title and metadata</button>
      <button v-if="item.url" @click="refreshMetadata(item)">
        <RefreshCw />{{ isScreen(item.media_type) ? 'Refresh linked source' : 'Refresh metadata' }}
      </button>
      <button v-if="item.youtube_id" @click="readTranscript(item)"><Captions />Transcript</button>
      <template v-if="!item.youtube_id">
        <small v-if="item.site_blocked">Blocked in Preferences</small>
        <BlockSource v-else-if="item.site" kind="site" :value="item.site" />
        <small v-else-if="item.url">Site blocking requires a full domain or IP address.</small>
      </template>
    </div>
    <component
      :is="isScreen(item.media_type) ? 'details' : 'div'"
      v-if="item.url || !isScreen(item.media_type)"
    >
      <summary v-if="isScreen(item.media_type)">Linked source details</summary>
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
    </component>
    <p
      class="description"
      v-if="isScreen(item.media_type) && !item.url && item.metadata.description"
    >
      {{ item.metadata.description }}
    </p>
    <p>
      {{ item.source === 'agent' ? item.agent || 'Agent pick' : 'Your entry' }} ·
      {{ item.created }} UTC
    </p>
    <p v-if="item.refreshed_at && !isScreen(item.media_type)">
      Last updated · {{ new Date(item.refreshed_at * 1000).toLocaleString() }}
    </p>
  </details>
</template>
