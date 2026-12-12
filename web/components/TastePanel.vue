<script setup>
import { computed, ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'
import ChoiceButtons from './ChoiceButtons.vue'

const ui = useLibrary()
const saved = computed(() => ui.info.taste)
const baseline = ref(saved.value)
const draft = ref({ ...baseline.value.profile })
const dirty = computed(() =>
  Object.entries(draft.value).some(([key, value]) => value !== baseline.value.profile[key]),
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
  draft.value = { ...saved.value.profile }
}
watch(saved, () => {
  if (!dirty.value) reset()
})

function save() {
  if (stale.value || invalidRange.value) return
  ui.run(async () => {
    const profile = { ...draft.value }
    for (const key of ['min_minutes', 'max_minutes']) {
      if (profile[key] === '') profile[key] = null
    }
    const revision = baseline.value.revision
    await ui.api('/taste', 'PUT', { revision, profile })
    baseline.value = { revision: revision + 1, profile }
    draft.value = { ...profile }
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
    <p v-if="stale" role="alert">
      The saved profile changed. Your draft is still here. Load the saved profile to discard this
      draft.
    </p>
    <div class="actions">
      <button class="primary" :disabled="!dirty || stale || !!invalidRange">Save profile</button>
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
