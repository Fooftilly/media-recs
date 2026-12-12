<script setup>
import { useLibrary } from '../useLibrary'
import { toRefs } from 'vue'
const ui = useLibrary()
const { info } = toRefs(ui)
</script>
<template>
  <h2>Library statistics</h2>
  <div class="grid">
    <p v-for="(n, k) in info.stats" :key="k">{{ k }} · {{ n }}</p>
  </div>
  <p>
    Acceptance ·
    {{
      info.stats.recommended
        ? ((100 * info.stats.accepted) / info.stats.recommended).toFixed(1) + '%'
        : 'No recommendations yet'
    }}
    (liked agent picks divided by all saved agent picks)
  </p>
</template>
