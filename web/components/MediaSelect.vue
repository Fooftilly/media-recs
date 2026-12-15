<script setup>
import { ref } from 'vue'
import { mediaGroups, mediaLabels } from '../media'
import ChoiceButtons from './ChoiceButtons.vue'

const value = defineModel()
defineProps({ anyType: Boolean, filter: Boolean, required: Boolean })
const menu = ref()
function choose(id) {
  value.value = id
  menu.value.open = false
  menu.value.querySelector('summary').focus()
}
</script>
<template>
  <details ref="menu" class="media-picker">
    <summary>
      Media type ·
      {{
        mediaLabels[value] ||
        (filter || anyType ? 'All media types' : required ? 'Choose a type' : 'Detect from link')
      }}
    </summary>
    <ChoiceButtons
      v-if="filter || !required"
      label="General"
      :model-value="value || ''"
      :options="[{ id: '', label: filter || anyType ? 'All media types' : 'Detect from link' }]"
      @update:model-value="choose"
    />
    <ChoiceButtons
      v-for="(options, group) in mediaGroups"
      :key="group"
      :label="group"
      show-label
      :model-value="value"
      :options="[
        ...(filter && options.book ? [{ id: 'reading', label: 'All reading' }] : []),
        ...Object.entries(options).map(([id, label]) => ({ id, label })),
      ]"
      @update:model-value="choose"
    />
  </details>
</template>
<style scoped>
.media-picker {
  margin: 10px 0 16px;
}
summary {
  cursor: pointer;
  font-weight: 600;
  font-size: 14px;
  color: inherit;
  padding: 8px 0;
}
.media-picker[open] {
  padding: 6px 14px 14px;
  background: var(--surface);
  border-radius: 12px;
}
</style>
