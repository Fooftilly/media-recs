<script setup>
import { computed, ref, watchEffect } from 'vue'
import { useLibrary } from '../useLibrary'

const props = defineProps({ direction: { type: Number, required: true } })
const ui = useLibrary()
const marker = ref(null)
const failed = computed(() => ui.edgeError?.direction === props.direction)
function load() {
  ui.run(null, 'scroll', {
    direction: props.direction,
    nearby: () => {
      const rect = marker.value?.getBoundingClientRect()
      return rect && rect.bottom >= -600 && rect.top <= window.innerHeight + 600
    },
  })
}
watchEffect(
  (cleanup) => {
    if (
      ui.reading ||
      !ui.pageReady ||
      failed.value ||
      !marker.value ||
      !window.IntersectionObserver
    )
      return
    const target = marker.value
    let active = true
    const observer = new IntersectionObserver(
      (entries) => {
        if (active && entries.at(-1)?.isIntersecting) load()
      },
      { rootMargin: '600px 0px' },
    )
    observer.observe(target)
    cleanup(() => {
      active = false
      observer.disconnect()
    })
  },
  { flush: 'post' },
)
</script>

<template>
  <div class="edge" ref="marker">
    <span role="alert" v-if="failed">{{ ui.edgeError.message }}</span>
    <button :disabled="ui.reading" @click="load">
      {{
        ui.extending === direction
          ? 'Loading…'
          : failed
            ? 'Retry'
            : direction === 1
              ? 'Load more'
              : 'Load earlier'
      }}
    </button>
  </div>
</template>

<style scoped>
.edge {
  display: flex;
  justify-content: center;
  gap: 10px;
  align-items: center;
  padding: 18px 0;
  flex-wrap: wrap;
}
</style>
