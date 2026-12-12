<script setup>
import { computed } from 'vue'
const props = defineProps({
  label: { type: String, required: true },
  options: { type: Array, required: true },
  showLabel: Boolean,
})
const selected = defineModel()
const choices = computed(() =>
  props.options.map((value) =>
    typeof value === 'object'
      ? value
      : { id: value, label: String(value).replace(/^./, (c) => c.toUpperCase()) },
  ),
)
</script>
<template>
  <div class="choices" role="group" :aria-label="label">
    <span v-if="showLabel" class="caption">{{ label }}</span>
    <button
      v-for="choice in choices"
      :key="choice.id"
      type="button"
      :aria-pressed="selected === choice.id"
      @click="selected = choice.id"
    >
      {{ choice.label }}
    </button>
  </div>
</template>
