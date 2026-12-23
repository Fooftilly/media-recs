<script setup>
import { Ellipsis } from '@lucide/vue'
import { useLibrary } from '../useLibrary'
import { theme } from '../theme'
import ChoiceButtons from './ChoiceButtons.vue'
import DropMenu from './DropMenu.vue'
const ui = useLibrary()
</script>
<template>
  <DropMenu label="View options" class="view-menu">
    <template #label><Ellipsis /></template>
    <ChoiceButtons
      label="Browsing"
      show-label
      v-model="ui.browsing"
      :options="[
        { id: 'scroll', label: 'Infinite scroll' },
        { id: 'pages', label: 'Pages' },
      ]"
    />
    <ChoiceButtons
      label="Theme"
      show-label
      v-model="theme"
      :options="[{ id: '', label: 'System' }, 'light', 'dark']"
    />
  </DropMenu>
</template>
<style scoped>
.view-menu :deep(summary) {
  justify-content: center;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  color: var(--muted);
}
.view-menu :deep(summary:hover) {
  background: var(--surface);
}
.view-menu :deep(.caption) {
  width: 100%;
}
.choices + .choices {
  margin-top: 12px;
}
</style>
