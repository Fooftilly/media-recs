<script setup>
import { useLibrary } from '../useLibrary'
const ui = useLibrary()
defineProps({ item: { type: Object, required: true } })
const { show } = ui
async function readTranscript(item) {
  await ui.run(async () => {
    const { text } = await ui.api('/items/' + item.id + '/transcript')
    show('transcript', item, text)
  })
}
function refreshMetadata(item) {
  ui.run(() => ui.api('/items/' + item.id + '/refresh', 'POST'))
}
</script>
<template>
  <details>
    <summary>Metadata · {{ item.metadata_status }}</summary>
    <p>
      {{ item.source === 'agent' ? item.agent || 'Agent pick' : 'Your link' }} ·
      {{ item.created }} UTC
    </p>
    <p v-if="item.metadata.language">Language · {{ item.metadata.language }}</p>
    <p v-if="item.metadata.duration_seconds != null">
      Duration · {{ item.metadata.duration_seconds }} seconds
    </p>
    <p v-if="item.refreshed_at">
      Last successful update · {{ new Date(item.refreshed_at * 1000).toLocaleString() }}
    </p>
    <p v-if="item.failure">{{ item.failure }}</p>
    <p v-if="item.metadata_status === 'failed'">Lookup failed. A retry is scheduled.</p>
    <p v-if="item.metadata_status === 'unavailable'">
      Source unavailable. Previous details are retained.
    </p>
    <p v-if="item.metadata.title">{{ item.metadata.title }}</p>
    <p v-if="item.metadata.description">{{ item.metadata.description }}</p>
    <p v-if="item.metadata.categories?.length">{{ item.metadata.categories.join(' · ') }}</p>
    <p v-if="item.metadata.tags?.length">{{ item.metadata.tags.join(', ') }}</p>
    <div class="actions">
      <button @click="refreshMetadata(item)">Refresh metadata</button>
      <button @click="show('edit', item)">Edit title and metadata</button>
      <button v-if="item.youtube_id" @click="readTranscript(item)">Transcript</button>
    </div>
  </details>
</template>
