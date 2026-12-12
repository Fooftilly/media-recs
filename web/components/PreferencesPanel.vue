<script setup>
import { useLibrary } from '../useLibrary'
import { reactive, toRefs } from 'vue'
const ui = useLibrary()
const { info } = toRefs(ui)
const rule = reactive({ kind: 'topic', preference: 'exclude', value: '' })
const { change } = ui
function saveRule() {
  ui.run(async () => {
    await ui.api('/rules', 'POST', rule)
    rule.value = ''
  })
}
</script>
<template>
  <h2>Recommendation rules</h2>
  <p>
    Exclude a video by URL or ID, a channel by name or ID, or a topic by phrase. Channel preferences
    guide future picks.
  </p>
  <form class="actions" @submit.prevent="saveRule">
    <select v-model="rule.kind" aria-label="Rule type" @change="rule.preference = 'exclude'">
      <option>video</option>
      <option>channel</option>
      <option>topic</option>
    </select>
    <input required placeholder="Channel, topic or video" v-model.trim="rule.value" />
    <select v-model="rule.preference" aria-label="Preference">
      <option>exclude</option>
      <option v-if="rule.kind === 'channel'">prefer</option>
      <option v-if="rule.kind === 'channel'">avoid</option>
    </select>
    <button class="primary">Save rule</button>
  </form>
  <div class="actions" v-for="r in info.rules" :key="r.id">
    {{ r.preference }} · {{ r.kind }} · {{ r.value }}
    <button @click="change('/rules/' + r.id, 'DELETE')">Remove rule</button>
  </div>
</template>
