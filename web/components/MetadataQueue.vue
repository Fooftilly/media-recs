<script setup>
import { useLibrary } from '../useLibrary'
import { ref, toRefs } from 'vue'
const ui = useLibrary()
const { info, settings } = toRefs(ui)
const health = ref({})
const { change } = ui
function saveSettings() {
  const changes = {}
  for (const field of ['automatic', 'days', 'retry_hours']) {
    if (ui.settings[field] !== ui.info.settings[field]) changes[field] = ui.settings[field]
  }
  return ui.run(async () => {
    if (Object.keys(changes).length) {
      await ui.api('/settings', 'PATCH', changes)
      Object.assign(ui.info.settings, changes)
    }
    ui.notice = 'Settings saved'
  })
}
function diagnose() {
  ui.run(async () => {
    health.value = await ui.api('/health')
  })
}
</script>
<template>
  <h2>Metadata queue</h2>
  <p>
    {{ info.due }} due of {{ info.stats.total }} ·
    {{ info.active ? 'Fetching #' + info.active : 'Idle' }}
  </p>
  <progress :max="info.stats.total || 1" :value="info.stats.total - info.due"></progress>
  <p v-for="(until, source) in info.paused" :key="source" class="paused">
    {{ source }} is limiting requests · Paused until {{ new Date(until * 1000).toLocaleString() }}
  </p>
  <div class="actions">
    <span v-for="(count, state) in info.queue" :key="state">{{ state }} · {{ count }}</span>
    <button @click="change('/retry', 'POST')">Retry failed lookups</button>
  </div>
  <p v-if="Object.keys(info.paused || {}).length">
    Entries from a paused source stay queued. Retry failed lookups ends the pause early.
  </p>
  <form @submit.prevent="saveSettings">
    <label
      ><input type="checkbox" v-model="settings.automatic" /> Automatically fetch metadata and load
      thumbnails</label
    >
    <p>
      Turning this off stops new automatic requests after the current lookup. Manual requests still
      run.
    </p>
    <div class="grid">
      <label
        >Refresh after days<input
          type="number"
          min="1"
          max="3650"
          required
          v-model.number="settings.days"
      /></label>
      <label
        >Retry after hours<input
          type="number"
          min="1"
          max="8760"
          required
          v-model.number="settings.retry_hours"
      /></label>
    </div>
    <button>Save settings</button>
  </form>
  <button @click="diagnose">Run diagnostics</button>
  <p v-for="(value, key) in health" :key="key">{{ key }} · {{ value }}</p>
</template>
