<script setup>
import { computed, ref, watch } from 'vue'
import { mediaLabels } from '../media'
import { useLibrary } from '../useLibrary'
import { useReport } from '../useReport'
import ChoiceButtons from './ChoiceButtons.vue'
const ui = useLibrary()
const section = ref('Patterns'),
  topic = ref('')
const { data, error } = useReport(() =>
  section.value === 'Learning path'
    ? '/path?topic=' + encodeURIComponent(topic.value || ' ')
    : '/discovery',
)
const controls = ref(null),
  baseline = ref(null)
const fields = {
  channel_limit: 'Per channel',
  topic_limit: 'Per topic',
  channel_days: 'Channel cooldown in days',
  topic_days: 'Topic cooldown in days',
}
const dirty = computed(
  () =>
    JSON.stringify(controls.value) !== JSON.stringify(baseline.value?.analysis.controls ?? null),
)
function reset() {
  baseline.value = data.value
  controls.value = { ...data.value.analysis.controls }
}
watch(data, (value) => {
  if (value?.analysis && !dirty.value) reset()
})
function save() {
  ui.run(async () => {
    await ui.api('/discovery?revision=' + baseline.value.revision, 'PUT', { ...controls.value })
    controls.value = baseline.value = null
    ui.refreshVersion++
    ui.notice = 'Recommendation controls saved'
  })
}
</script>
<template>
  <h2>Discovery</h2>
  <ChoiceButtons
    label="Discovery sections"
    v-model="section"
    :options="['Patterns', 'Limits', 'Evaluation', 'Learning path', 'Similarity']"
  />
  <label v-if="section === 'Learning path'"
    >Topic or tag<input maxlength="100" v-model.trim="topic" placeholder="e.g. Routing"
  /></label>
  <p v-if="error" role="alert">{{ error }}</p>
  <p v-else-if="!data">Loading…</p>
  <template v-else-if="section === 'Learning path'">
    <p>Suggested order from saved media. Difficulty is estimated from titles and feedback.</p>
    <ol>
      <li v-for="row in data" :key="row.id">
        {{ row.stage }} · {{ mediaLabels[row.media_type] }} ·
        <a :href="row.url" target="_blank" rel="noreferrer">{{ row.title }}</a> ·
        {{ row.status }}
      </li>
    </ol>
    <p v-if="topic && !data.length">No available matches.</p>
  </template>
  <template v-else-if="section === 'Patterns'">
    <p>
      Feedback on {{ data.analysis.reviewed }} items. These estimates guide assistants. Edit Taste
      to set explicit preferences. Specific complaints count against the relevant dimension only.
    </p>
    <div class="actions">
      <span v-for="(n, label) in data.analysis.feedback" :key="label">{{ label }} · {{ n }}</span>
    </div>
    <details v-for="(rows, name) in data.analysis.patterns" :key="name" :open="name === 'topics'">
      <summary>{{ name }}</summary>
      <p v-for="r in rows" :key="r.creator || r.label">
        <strong>{{ name === 'media' ? mediaLabels[r.label] : r.label }}</strong>
        <small v-if="r.creator?.startsWith('id:') && r.creator.slice(3) !== r.label">{{
          r.creator.slice(3)
        }}</small>
        · {{ r.favorites }} favorites · {{ r.likes }} liked · {{ r.dislikes }} disliked ·
        {{ r.neutral }} neutral · {{ r.other_reason }} other reasons
      </p>
    </details>
  </template>
  <form v-else-if="section === 'Limits' && controls" @submit.prevent="save">
    <p>
      Set a maximum per batch and a waiting period after an assistant pick. Zero disables a rule.
      Topic rules use exact tags.
    </p>
    <div class="grid">
      <label v-for="(name, key) in fields" :key="key"
        >{{ name
        }}<input
          required
          type="number"
          min="0"
          :max="key.endsWith('days') ? 365 : 25"
          v-model.number="controls[key]"
      /></label>
    </div>
    <p v-if="baseline.revision !== data.revision">
      Another tab changed these limits. Reload to use the latest values.
    </p>
    <div class="actions">
      <button :disabled="!dirty || baseline.revision !== data.revision">Save limits</button
      ><button type="button" @click="reset">Reload limits</button>
    </div>
  </form>
  <template v-else-if="section === 'Evaluation'">
    <p>
      Like rate among rated picks. At least three ratings per row are required. Strategies use
      labels supplied by assistants.
    </p>
    <div v-for="(rows, group) in data.evaluation" :key="group">
      <h3>{{ group }}</h3>
      <p v-if="!rows.length">No recorded picks.</p>
      <p v-for="r in rows" :key="r.label">
        <strong>{{ r.label }}</strong> · {{ r.liked }} liked of {{ r.rated }} rated ·
        {{ r.picks }} picks ·
        {{ r.percent === null ? 'More feedback needed' : r.percent + '%' }}
      </p>
    </div>
  </template>
  <template v-else-if="section === 'Similarity'">
    <p>
      Match titles, creators, tags, descriptions, screen genres and overviews on this computer.
      Building the index enables automatic updates while the owner app runs. No model downloads.
    </p>
    <p role="status">
      <span v-if="data.index.state === 'disabled'">Disabled</span>
      <span v-else-if="data.index.state === 'stale'">Waiting for automatic refresh</span>
      <span v-else-if="data.index.state === 'building'">Building local index…</span>
      <span v-else-if="data.index.state === 'error'">Refresh failed. Retrying automatically.</span>
      <span v-else-if="data.index.state === 'empty'">No indexable terms yet</span>
      <span v-else
        >Ready · {{ data.index.vectors }} indexed of {{ data.index.total }} ·
        {{ data.index.indexed }} UTC</span
      >
    </p>
    <div class="actions">
      <button
        :disabled="data.index.state === 'building'"
        @click="ui.change('/similarity?background=true', 'POST')"
      >
        {{ data.index.state === 'disabled' ? 'Build local index' : 'Rebuild' }}
      </button>
      <button v-if="data.index.state !== 'disabled'" @click="ui.change('/similarity', 'DELETE')">
        Disable and erase index
      </button>
    </div>
  </template>
</template>
<style scoped>
summary,
h3 {
  text-transform: capitalize;
  cursor: pointer;
  font-weight: 600;
  margin: 0.7rem 0;
}
li {
  margin: 0.4rem 0;
  overflow-wrap: anywhere;
}
</style>
