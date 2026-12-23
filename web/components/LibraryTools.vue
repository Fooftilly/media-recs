<script setup>
import ImportReview from './ImportReview.vue'
import BrowserCapture from './BrowserCapture.vue'
import FullBackups from './FullBackups.vue'
import RememberedBrowsers from './RememberedBrowsers.vue'
import YouTubeCompanion from './YouTubeCompanion.vue'
import ChoiceButtons from './ChoiceButtons.vue'
import { useLibrary } from '../useLibrary'
import { ref, toRefs, watch } from 'vue'
const ui = useLibrary()
const { topic } = toRefs(ui)
const playlist = ref(''),
  importMode = ref('merge'),
  oldTag = ref(''),
  newTag = ref(''),
  upload = ref(null)
function mergeTags() {
  if (confirm('Rename or merge this tag across the entire library?'))
    ui.change('/tags/merge', 'POST', { old: oldTag.value, new: newTag.value })
}
const exporting = ref(false)
const exportError = ref('')
async function download(fmt) {
  if (exporting.value) return
  exporting.value = true
  exportError.value = ''
  try {
    const result = await ui.api('/export/' + fmt, 'GET', undefined, { binary: true })

    const a = document.createElement('a')
    a.href = URL.createObjectURL(result)
    a.download = 'media-recs-' + new Date().toISOString().slice(0, 10) + '.' + fmt
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 30000)
  } catch (error) {
    exportError.value = error.message
  } finally {
    exporting.value = false
  }
}
const restoreWarning = [
  'Replacing the library overwrites all items, groups, rules and the taste profile.',
  'It permanently deletes saved searches, smart groups, the Save for later queue and its order, and all recycle bin entries.',
  'It also clears recommendation evidence, playback positions and the local similarity index.',
  'Make a full SQLite backup first. JSON and CSV exports cannot restore these records.',
  'Manual lookups in the archive will resume even if automatic requests are paused.',
].join(' ')
const batch = ref(null)
function finishBatch(result) {
  if (batch.value.playlist) playlist.value = ''
  else {
    upload.value.value = ''
    importMode.value = 'merge'
    ui.clearSelection()
  }
  batch.value = null
  ui.page = 1
  ui.reportHidden(result.ids)
}
const preview = ref(null)
watch(importMode, () => {
  preview.value = null
})
function importFile() {
  const file = upload.value.files[0]
  const mode = importMode.value
  if (!file) return
  const checked = preview.value
  if (mode === 'restore' && checked && !confirm(restoreWarning + '\n\nReplace the library?')) return
  const api = ui.api
  ui.run(async () => {
    if (file.size > 200_000_000) throw Error('Use the offline restore command for large files.')
    const body = checked?.body ?? {
      mode,
      format: file.name.toLowerCase().endsWith('.csv') ? 'csv' : 'json',
      text: await file.text(),
    }
    if (mode !== 'restore') {
      batch.value = { source: body, api }
      return
    }
    if (!checked) {
      const info = await api('/import/preview', 'POST', body)
      preview.value = { body, info }
      return
    }
    const result = await api('/import', 'POST', body)
    preview.value = null
    ui.notice = result.added + ' added · ' + result.existing + ' existing'
    if (mode === 'restore') {
      ui.recycleUndo = null
      ui.changeUndo = null
      ui.hidden = null
    }
    importMode.value = 'merge'
    ui.clearSelection()
    ui.group = null
    upload.value.value = ''
  })
}
function importPlaylist() {
  ui.run(async () => {
    ui.notice = 'Reading playlist…'
    const api = ui.api
    const source = await api('/playlist/preview', 'POST', {
      url: playlist.value,
      group_id: ui.topic?.id ?? null,
    })
    batch.value = { source, api, playlist: true }
    ui.notice = ''
  })
}
</script>
<template>
  <h2>Import and export</h2>
  <h3>Portable JSON or CSV</h3>
  <p>
    Includes items, feedback, status, groups, tags, rules, profile, recommendation sessions,
    metadata, transcripts, episode progress and reading or course progress. Replacement keeps local
    settings, credentials and operation history. It clears saved views, queue order, recycle
    entries, playback positions, recommendation evidence and the similarity index.
  </p>
  <div class="actions">
    <button :disabled="exporting" @click="download('json')">Export JSON</button
    ><button :disabled="exporting" @click="download('csv')">Export CSV</button>
  </div>
  <p v-if="exportError" role="alert">{{ exportError }}</p>
  <FullBackups />
  <ImportReview
    v-if="batch"
    :source="batch.source"
    :api="batch.api"
    @done="finishBatch"
    @cancel="batch = null"
  />
  <div v-show="!batch">
    <h3>Import JSON or CSV</h3>
    <form class="actions" @submit.prevent="importFile">
      <input
        type="file"
        required
        accept=".csv,.json"
        ref="upload"
        aria-label="Choose archive"
        @change="preview = null"
      />
      <ChoiceButtons
        label="Import mode"
        v-model="importMode"
        :options="[
          { id: 'merge', label: 'Add missing links' },
          { id: 'likes', label: 'Import liked videos' },
          { id: 'restore', label: 'Replace from archive' },
        ]"
      />
      <button>
        {{
          importMode === 'restore' ? (preview ? 'Import file' : 'Preview archive') : 'Preview file'
        }}
      </button>
      <p v-if="preview" role="status">
        {{ preview.info.format }} · compatible with {{ preview.info.version }} ·
        {{ preview.info.items }} items. Validated in a temporary library. No live changes yet.
      </p>
    </form>
    <p v-if="importMode === 'restore'" role="alert">{{ restoreWarning }}</p>
    <p v-else>Liked-video files set matching ratings to Like.</p>
    <form class="actions" @submit.prevent="importPlaylist">
      <input type="url" v-model="playlist" required placeholder="Public YouTube playlist URL" />
      <button>Preview playlist{{ topic ? ' into ' + topic.name : '' }}</button>
    </form>
  </div>
  <BrowserCapture />
  <YouTubeCompanion />
  <RememberedBrowsers />
  <h3>Rename or merge tags</h3>
  <form class="actions" @submit.prevent="mergeTags">
    <div
      class="choices scroll-choices"
      role="group"
      aria-label="Existing tags"
      v-if="ui.info?.tags.length"
    >
      <button
        v-for="tag in ui.info.tags
          .filter((t) => t.toLowerCase().includes(oldTag.toLowerCase()))
          .slice(0, 40)"
        :key="tag"
        type="button"
        :aria-pressed="oldTag === tag"
        @click="oldTag = tag"
      >
        {{ tag }}
      </button>
    </div>
    <input required v-model="oldTag" placeholder="Existing tag" />
    <input required v-model="newTag" placeholder="Target tag" /><button>Rename or merge</button>
  </form>
</template>
