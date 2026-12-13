<script setup>
import { isScreen, publisherFields } from '../media'
import { computed } from 'vue'
import { RotateCcw } from '@lucide/vue'
import { useLibrary } from '../useLibrary'

const ui = useLibrary()
const props = defineProps({
  mediaType: String,
  matched: Boolean,
  item: { type: Object, required: true },
})
const title = defineModel('title')
const fixes = defineModel('fixes', { required: true })
const video = computed(() => !!props.item.youtube_id)
const source = computed(() => ({ ...props.item.metadata, ...props.item.defaults }))
const fields = computed(() => {
  const linked = props.item.url || video.value
  const manualScreen = !linked && isScreen(props.mediaType)
  const titleLabel = video.value ? 'Video title' : linked ? 'Page title' : 'Metadata title'
  return [
    ['title', titleLabel],
    ...publisherFields(props.item),
    ['author', video.value ? 'Uploader' : 'Author'],
    ['language', 'Language'],
    ['published', 'Published'],
    ['duration_seconds', manualScreen ? 'Runtime (seconds)' : 'Duration (seconds)'],
    ['description', 'Description'],
  ].filter(([key]) => {
    // Retain corrections and unsaved edits even when a change of type hides empty fields.
    if (props.item.metadata?.[key] != null || key in fixes.value) return true
    if (key === 'title') return linked
    if (key === 'author' || key === 'published') return !manualScreen
    return true
  })
})

// Keep edits separate so background refreshes can update untouched fields.
function edit(key, input) {
  const value = input.type === 'number' && input.value !== '' ? input.valueAsNumber : input.value
  if (value === source.value[key]) delete fixes.value[key]
  else fixes.value[key] = value
}
</script>
<template>
  <label
    >Library title
    <input
      v-model="title"
      :required="!item.url"
      maxlength="250"
      :placeholder="fixes.title || source.title || 'Optional display name'"
    />
    <span v-if="item.url">Leave blank to use the {{ video ? 'video' : 'page' }} title.</span>
  </label>
  <component :is="isScreen(mediaType) ? 'details' : 'div'">
    <summary v-if="isScreen(mediaType)">
      {{ item.url ? 'Linked source details' : 'Manual details' }}
    </summary>
    <p v-if="matched">The selected match supplies runtime and language until you remove it.</p>
    <div v-if="item.url || !isScreen(mediaType)" class="source-head">
      <h3>{{ video ? 'YouTube metadata' : item.url ? 'Page metadata' : 'Work details' }}</h3>
      <span class="state" :class="item.metadata_status">{{ item.metadata_status }}</span>
    </div>
    <p v-if="item.failure" class="blocked">{{ item.failure }}</p>
    <p v-else-if="item.metadata_status === 'queued'">
      {{
        ui.info.active === item.id
          ? 'Fetching details…'
          : ui.info.settings.automatic
            ? 'Waiting for a lookup.'
            : 'Automatic lookups are off. Use Refresh metadata to fetch details.'
      }}
    </p>
    <p v-if="item.url">Edit a field to override it. Reset or clear it to use the source again.</p>
    <div class="metadata-fields">
      <div
        v-for="[key, label] of fields"
        :key="key"
        :class="{ wide: ['title', 'description'].includes(key) }"
      >
        <div class="field-head">
          <label :for="'meta-' + key">{{ label }}</label>
          <button
            type="button"
            v-if="key in fixes && fixes[key] !== ''"
            @click="delete fixes[key]"
            :aria-label="'Reset ' + label + ' to source'"
          >
            <RotateCcw />Reset
          </button>
        </div>
        <component
          :is="key === 'description' ? 'textarea' : 'input'"
          :id="'meta-' + key"
          :value="fixes[key] ?? source[key] ?? ''"
          :type="key === 'duration_seconds' ? 'number' : 'text'"
          :step="key in fixes ? 1 : 'any'"
          min="0"
          rows="3"
          maxlength="5000"
          :placeholder="String(source[key] ?? 'Not provided')"
          @input="edit(key, $event.target)"
        />
      </div>
    </div>
  </component>
</template>
