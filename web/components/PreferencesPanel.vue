<script setup>
import ChoiceButtons from './ChoiceButtons.vue'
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
    Exclude a video by URL or ID, a creator by name or channel ID, or a topic by phrase. Channel
    preferences guide future picks.
  </p>
  <form class="actions" @submit.prevent="saveRule">
    <ChoiceButtons
      label="Rule type"
      v-model="rule.kind"
      :options="['video', 'channel', 'topic']"
      @update:model-value="rule.preference = 'exclude'"
    />
    <input
      aria-label="Channel, topic or video"
      required
      placeholder="Channel, topic or video"
      v-model.trim="rule.value"
    />
    <ChoiceButtons
      label="Preference"
      v-model="rule.preference"
      :options="rule.kind === 'channel' ? ['exclude', 'prefer', 'avoid'] : ['exclude']"
    />
    <button class="primary">Save rule</button>
  </form>
  <div class="actions" v-for="r in info.rules" :key="r.id">
    {{ r.preference }} · {{ r.kind }} · {{ r.value }}
    <button @click="change('/rules/' + r.id, 'DELETE')">Remove rule</button>
  </div>
</template>
