<script setup>
const scopes = defineModel({ type: Array, required: true })
const permissions = {
  block_channel: 'Block YouTube channels by ID',
  status: 'Check saved and rated status',
  tag_suggestions: 'Search existing tag names',
  details: 'Read rating and comment',
  rate: 'Save and rate videos',
  tag: 'Add tags',
  group: 'Add to existing groups',
  progress: 'Read and write playback position',
  watched: 'Mark pending or in-progress videos watched and clear playback on completion',
}
</script>
<template>
  <div class="actions">
    <button type="button" @click="scopes = [...new Set([...scopes, 'rate', 'status'])]">
      Quick ratings</button
    ><button type="button" @click="scopes = []">Save only</button>
  </div>
  <div class="grid">
    <label v-for="(label, scope) in permissions" :key="scope"
      ><input type="checkbox" v-model="scopes" :value="scope" />{{ label }}</label
    >
  </div>
</template>
