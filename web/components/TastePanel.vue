<script setup>
import { computed, ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'
import MediaSelect from './MediaSelect.vue'
import ChoiceButtons from './ChoiceButtons.vue'

const ui = useLibrary()
const saved = computed(() => ui.info.taste)
const baseline = ref(saved.value)
function copy(profile) {
  return { ...profile, overrides: profile.overrides.map((rule) => ({ ...rule })) }
}
const draft = ref(copy(saved.value.profile))
const dirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(baseline.value.profile))
function addRule() {
  draft.value.overrides.push({
    media_type: null,
    topic: '',
    level: null,
    discovery: null,
    languages: '',
    formats: '',
    avoid: '',
  })
}
const invalidRule = computed(() =>
  draft.value.overrides.some(
    (r) =>
      (!r.media_type && !r.topic.trim()) ||
      !(r.level || r.discovery || r.languages.trim() || r.formats.trim() || r.avoid.trim()),
  ),
)
const stale = computed(() => saved.value.revision !== baseline.value.revision)
const invalidRange = computed(
  () =>
    draft.value.min_minutes &&
    draft.value.max_minutes &&
    draft.value.min_minutes > draft.value.max_minutes,
)

function reset() {
  baseline.value = saved.value
  draft.value = copy(saved.value.profile)
}
watch(saved, () => {
  if (!dirty.value) reset()
})

function save() {
  if (stale.value || invalidRange.value || invalidRule.value) return
  ui.run(async () => {
    const profile = copy(draft.value)
    for (const key of ['min_minutes', 'max_minutes']) {
      if (profile[key] === '') profile[key] = null
    }
    const revision = baseline.value.revision
    await ui.api('/taste', 'PUT', { revision, profile })
    baseline.value = { revision: revision + 1, profile }
    draft.value = copy(profile)
    ui.notice = 'Taste profile saved'
  })
}
</script>

<template>
  <h2>Taste profile</h2>
  <p>
    Connected assistants can read these preferences. All fields are optional. Use Preferences for
    permanent exclusions.
  </p>
  <form class="taste" @submit.prevent="save">
    <div class="steps">
      <section>
        <h3>1. Choose your interests</h3>
        <label
          >Topics you enjoy
          <textarea
            v-model="draft.interests"
            maxlength="500"
            rows="3"
            placeholder="Networking, history, film criticism"
          ></textarea>
        </label>
        <label
          >Formats you enjoy
          <input
            v-model="draft.formats"
            maxlength="300"
            placeholder="Hands-on labs, interviews, documentaries"
          />
        </label>
        <label
          >What you want less of
          <input
            v-model="draft.avoid"
            maxlength="300"
            placeholder="Long introductions, repeated news"
          />
        </label>
      </section>
      <section>
        <h3>2. Fine-tune the mix</h3>
        <ChoiceButtons
          label="Level"
          show-label
          :options="['any', 'beginner', 'intermediate', 'advanced']"
          v-model="draft.level"
        />
        <ChoiceButtons
          label="Discovery"
          show-label
          :options="[
            { id: 'familiar', label: 'Stay familiar' },
            'balanced',
            { id: 'explore', label: 'Explore more' },
          ]"
          v-model="draft.discovery"
        />
        <label
          >Preferred languages
          <input v-model="draft.languages" maxlength="120" placeholder="English, Serbian" />
        </label>
        <div class="range">
          <label
            >Min minutes<input
              v-model.number="draft.min_minutes"
              type="number"
              min="1"
              max="1440"
              placeholder="Any"
          /></label>
          <label
            >Max minutes<input
              v-model.number="draft.max_minutes"
              type="number"
              min="1"
              max="1440"
              placeholder="Any"
          /></label>
        </div>
        <p v-if="invalidRange" role="alert">Minimum duration cannot exceed maximum duration.</p>
      </section>
    </div>
    <h3>Preference overrides</h3>
    <p>
      Set a media type, an exact topic tag or both. Topic settings override media settings. A
      combined match wins. Later matches of equal priority win for each field. Empty fields inherit
      the previous setting.
    </p>
    <fieldset v-for="(rule, index) in draft.overrides" :key="index">
      <legend>Override {{ index + 1 }}</legend>
      <MediaSelect
        any-type
        :model-value="rule.media_type"
        @update:model-value="rule.media_type = $event || null"
      />
      <label>Topic tag<input maxlength="60" v-model="rule.topic" placeholder="All topics" /></label>
      <ChoiceButtons
        label="Override level"
        show-label
        :options="[{ id: null, label: 'Inherit' }, 'any', 'beginner', 'intermediate', 'advanced']"
        v-model="rule.level"
      />
      <ChoiceButtons
        label="Override discovery"
        show-label
        :options="[{ id: null, label: 'Inherit' }, 'familiar', 'balanced', 'explore']"
        v-model="rule.discovery"
      />
      <label>Languages<input maxlength="120" v-model="rule.languages" /></label>
      <label>Formats<input maxlength="300" v-model="rule.formats" /></label>
      <label>What to avoid<input maxlength="300" v-model="rule.avoid" /></label>
      <button type="button" @click="draft.overrides.splice(index, 1)">Remove override</button>
    </fieldset>
    <button type="button" :disabled="draft.overrides.length >= 25" @click="addRule">
      Add override
    </button>
    <p v-if="invalidRule" role="alert">
      Choose a scope and at least one preference for each override.
    </p>
    <p v-if="stale" role="alert">
      The saved profile changed. Your draft is still here. Load the saved profile to discard this
      draft.
    </p>
    <div class="actions">
      <button class="primary" :disabled="!dirty || stale || !!invalidRange || invalidRule">
        Save profile
      </button>
      <button v-if="dirty || stale" type="button" @click="reset">
        {{ stale ? 'Load saved profile' : 'Discard changes' }}
      </button>
    </div>
  </form>
  <section class="examples">
    <h3>3. Give your assistant examples</h3>
    <p>
      {{ ui.info.stats.rated }} rated links. Add a favorite and a disappointment. Use Comment to
      explain each choice.
    </p>
    <div class="actions">
      <button @click="ui.show('links')">Add examples</button>
      <button :disabled="dirty" @click="ui.panel = 'Library tools'">Import liked videos</button>
      <button :disabled="dirty" @click="ui.panel = 'Preferences'">Set channel rules</button>
    </div>
  </section>
</template>

<style scoped>
fieldset {
  min-width: 0;
  border: 1px solid var(--line);
  border-radius: 12px;
  margin: 12px 0;
  padding: 16px;
}
fieldset button {
  margin-top: 12px;
}
.steps {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr));
  gap: 0 32px;
}
.taste label,
.taste .choices {
  display: block;
  margin-top: 16px;
}
.taste .choices {
  display: flex;
}
.range {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.taste .actions {
  margin-block: 20px;
}
.examples {
  border-top: 1px solid var(--line);
}
</style>
