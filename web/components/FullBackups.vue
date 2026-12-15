<script setup>
import { ref } from 'vue'
import { useLibrary } from '../useLibrary'
const ui = useLibrary()
const copies = ref([])
const listed = ref(false)
const result = ref(null)
const error = ref('')
const pending = ref(false)
const preview = ref(false)
const confirmed = ref(false)
async function run(action, name) {
  if (pending.value) return
  pending.value = true
  error.value = ''
  result.value = null
  confirmed.value = false
  preview.value = action === 'preview'
  try {
    const path = preview.value ? '/backups/' + name + '/preview' : '/backups'
    const data = await ui.api(path, action === 'list' ? 'GET' : 'POST', undefined, {
      standalone: true,
    })
    if (action === 'list') {
      copies.value = data
      listed.value = true
    } else {
      result.value = data
      if (!preview.value) copies.value = [data, ...copies.value]
    }
  } catch (e) {
    error.value = e.message
  } finally {
    pending.value = false
  }
}
</script>
<template>
  <section aria-label="Full library backups">
    <h3>Full SQLite backup</h3>
    <p>
      Includes all library data, queue order, saved searches, smart groups, playback, episode,
      reading and course progress, history, recycle bin, similarity index, settings and credential
      records. Keep copies private. Launcher preferences, external secrets and media files are
      separate.
    </p>
    <p>
      Save up to five manual copies beside this library. Move copies to private storage on another
      disk for disaster recovery. For databases over 1 GiB use the offline backup command.
    </p>
    <div class="actions">
      <button :disabled="pending" @click="run('create')">Create full backup</button>
      <button :disabled="pending" @click="run('list')">List full backups</button>
    </div>
    <p v-if="pending" role="status">Checking backup…</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <ul v-if="copies.length">
      <li v-for="copy in copies" :key="copy.name">
        <button :disabled="pending" @click="run('preview', copy.name)">
          Preview restore · {{ new Date(copy.created).toLocaleString() }}
        </button>
        <code>{{ copy.path }}</code>
      </li>
    </ul>
    <p v-else-if="!pending && listed">No manual backups found.</p>
    <div v-if="result">
      <p role="status">
        {{ preview ? 'Restore preview' : 'Verified backup saved' }} · {{ result.format }} ·
        compatible with {{ result.schema }}
      </p>
      <p>
        {{ result.items }} items · {{ result.queued }} queued · {{ result.views }} saved views ·
        {{ result.recycled }} recycle entries · {{ result.history }} history entries
      </p>
      <template v-if="preview">
        <p>
          Selected backup <code>{{ result.path }}</code>
        </p>
        <p>
          Full restore replaces the entire database and revokes named agent and browser keys. Issue
          new keys afterwards. A verified pre-restore copy is saved first for an existing library.
        </p>
        <p>
          Stop the owner app, MCP listeners and stdio clients. From the checkout with the virtual
          environment active, verify this trusted copy again.
        </p>
        <code>{{ result.preview }}</code>
        <label
          ><input type="checkbox" v-model="confirmed" />I understand the replacement and key
          revocation. Show the offline restore command.</label
        >
        <code v-if="confirmed">{{ result.restore }}</code>
      </template>
    </div>
  </section>
</template>
<style scoped>
code {
  display: block;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  padding: 8px;
  background: var(--surface);
}
li {
  margin-block: 8px;
}
</style>
