<script setup>
import { computed, ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'
import { completedLabel } from '../media'
import ChoiceButtons from './ChoiceButtons.vue'

const props = defineProps({ item: { type: Object, required: true } })
const ui = useLibrary()
const course = computed(() => props.item.media_type === 'course')
const units = computed(() => [...(course.value ? ['lesson', 'module'] : ['page']), 'percent'])
const saved = computed(() => props.item.progress)
const summary = computed(() => {
  const { unit, position, total } = saved.value
  if (unit === 'percent') return position + '%'
  const count = total ? position + ' of ' + total : String(position)
  if (unit === 'page') return 'Page ' + count
  return count + ' ' + unit + ((total ?? position) === 1 ? '' : 's') + ' completed'
})
const draft = ref(null)
const stale = computed(() => draft.value && draft.value.version !== props.item.edit_version)
function edit() {
  draft.value = {
    version: props.item.edit_version,
    newEntry: !saved.value,
    unit: saved.value?.unit ?? units.value[0],
    position: saved.value?.position ?? '',
    total: saved.value?.total ?? '',
    edition: saved.value?.edition ?? '',
  }
}
function choose(unit) {
  if (unit === draft.value.unit) return
  // Never reinterpret a page or lesson number as a percentage.
  draft.value.unit = unit
  draft.value.position = draft.value.total = ''
}
const percent = computed(() => draft.value?.unit === 'percent')
const positionLabel = computed(() => {
  if (percent.value) return 'Percent complete'
  return course.value ? 'Completed ' + draft.value.unit + 's' : 'Current page'
})
const changed = computed(() => {
  const old = saved.value
  const d = draft.value
  return !old || d.unit !== old.unit || d.position !== old.position || d.total !== (old.total ?? '')
})
const conflict = ref(false)
watch(
  () => props.item.edit_version,
  () => {
    conflict.value = false
  },
)
function save(reset) {
  if (!draft.value || ui.writing || stale.value || conflict.value) return
  const editor = draft.value
  const submitted = { ...editor }
  const { version, unit, position, total, edition } = submitted
  const { id, media_type } = props.item
  return ui.run(async () => {
    try {
      const result = await ui.api('/items/' + id + '/progress', 'PUT', {
        edit_version: version,
        media_type,
        progress: reset ? null : { unit, position, total: total === '' ? null : total, edition },
      })
      ui.progressUndo = {
        id: result.undo_id,
        message: reset ? 'Progress reset' : 'Progress saved',
        label: 'reading and course progress',
      }
      // The owner may have edited or reopened the form while this request was pending.
      if (
        draft.value === editor &&
        Object.entries(submitted).every(([key, value]) => editor[key] === value)
      ) {
        draft.value = null
      }
    } catch (error) {
      if (error.status === 409 && draft.value === editor && !stale.value) conflict.value = true
      throw error
    }
  })
}
</script>

<template>
  <div class="work-progress">
    <p v-if="saved">
      <strong>{{ summary }}</strong><span v-if="saved.edition"> · {{ saved.edition }}</span>
    </p>
    <button v-if="!draft" @click="edit">{{ saved ? 'Update progress' : 'Record progress' }}</button>
    <form v-else @submit.prevent="save(false)">
      <ChoiceButtons
        label="Progress unit"
        :options="units"
        :model-value="draft.unit"
        @update:model-value="choose"
      />
      <div class="counts">
        <label
          >{{ positionLabel }}
          <input
            type="number"
            inputmode="numeric"
            min="0"
            :max="percent ? 100 : draft.total || 1000000"
            required
            v-model.number="draft.position"
          />
        </label>
        <label v-if="!percent"
          >Total {{ draft.unit }}s (optional)
          <input
            type="number"
            inputmode="numeric"
            min="1"
            max="1000000"
            v-model.number="draft.total"
          />
        </label>
      </div>
      <label v-if="draft.newEntry"
        >{{ course ? 'Course version' : 'Edition' }} (optional)
        <input type="text" maxlength="120" v-model.trim="draft.edition" />
      </label>
      <small
        >Choose {{ completedLabel(item.media_type) }} separately when finished.
        <template v-if="!draft.newEntry"
          >Reset before changing the {{ course ? 'course version' : 'edition' }}. Reset keeps the
          current status.</template
        ></small
      >
      <p v-if="stale || conflict" role="alert">
        This item changed. Check the saved progress before editing again.
      </p>
      <div class="actions">
        <button v-if="conflict" type="button" @click="ui.refresh()">Refresh item</button>
        <button v-else-if="stale" type="button" @click="edit">Load saved progress</button>
        <template v-else>
          <button class="primary" :disabled="ui.writing || !changed">Save progress</button>
          <button v-if="saved" type="button" :disabled="ui.writing" @click="save(true)">
            Reset progress
          </button>
        </template>
        <button type="button" @click="draft = null">Cancel</button>
      </div>
    </form>
  </div>
</template>
<style scoped>
.work-progress {
  margin: 10px 0;
  overflow-wrap: anywhere;
}
.work-progress form {
  display: grid;
  gap: 10px;
  max-width: 32rem;
}
.counts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.counts label {
  flex: 1 1 9rem;
}
.work-progress label {
  display: grid;
  gap: 4px;
  min-width: 0;
}
.work-progress input {
  width: 100%;
  min-width: 0;
}
.work-progress small {
  line-height: 1.5;
}
</style>
