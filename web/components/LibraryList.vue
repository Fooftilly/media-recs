<script setup>
import { LibraryBig, SearchX } from '@lucide/vue'
import { useLibrary } from '../useLibrary'
import { computed, nextTick, ref, toRefs, watch } from 'vue'
import ScrollEdge from './ScrollEdge.vue'
import LibraryItem from './LibraryItem.vue'
const ui = useLibrary()
const { info } = toRefs(ui)
const continuous = computed(() => ui.browsing === 'scroll')
const first = computed(() => (ui.page - 1) * ui.batchSize + 1)
const last = computed(() => first.value + info.value.items.length - 1)
const feed = ref(null)
function start() {
  ui.goToPage(1)
  window.scrollTo(0, 0)
}
// Use a surviving visible card as an anchor. Rows vary in height as comments
// and metadata expand, so a fixed pixel estimate would cause jumps.
watch(
  () => info.value.items,
  async (items, previous) => {
    if (!continuous.value || !feed.value || items[0]?.id === previous[0]?.id) return
    const retained = new Set(items.map((item) => item.id))
    const anchor = [...feed.value.children].find((card) => {
      if (!retained.has(Number(card.dataset.item))) return false
      const rect = card.getBoundingClientRect()
      return rect.bottom > 0 && rect.top < window.innerHeight
    })
    if (!anchor) return
    const top = anchor.getBoundingClientRect().top
    await nextTick()
    if (anchor.isConnected) window.scrollBy(0, anchor.getBoundingClientRect().top - top)
  },
)
</script>
<template>
  <section v-if="!info.total && ui.filters.continue_view" class="empty">
    <LibraryBig />
    <h2>No matching saved items</h2>
    <p>
      Try another view or filter. Save an item for later or mark it In progress to see it in Up
      next.
    </p>
  </section>
  <section v-else-if="!info.total" class="empty">
    <SearchX v-if="info.stats.total" /><LibraryBig v-else />
    <h2>{{ info.stats.total ? 'No matching items' : 'Start with a few favorites' }}</h2>
    <p>
      {{
        info.stats.total
          ? 'Try a different filter or add links.'
          : 'Add a film, book, video or another favorite. Rate it to guide recommendations across your library.'
      }}
    </p>
    <button class="primary" @click="ui.show('links')">Add media</button>
  </section>
  <template v-else>
    <div v-if="continuous" class="position">
      <span role="status">{{ first }}–{{ last }} of {{ info.total }}</span>
      <button v-if="ui.page > 1" @click="start">Back to start</button>
    </div>
    <ScrollEdge v-if="continuous && ui.page > 1" :direction="-1" />
    <div ref="feed" class="feed" :class="ui.view">
      <LibraryItem v-for="item in info.items" :key="item.id" :data-item="item.id" :item="item" />
    </div>
    <ScrollEdge v-if="continuous && last < info.total" :direction="1" />
    <p class="end" v-else-if="continuous && info.total > ui.batchSize">End of results</p>
  </template>
</template>
<style scoped>
.position {
  display: flex;
  align-items: center;
  gap: 12px;
  color: var(--muted);
  font-size: 13px;
  min-height: 40px;
  margin-bottom: 8px;
}
.position button {
  position: fixed;
  right: 18px;
  top: calc(var(--top) + 8px);
  z-index: 2;
  box-shadow: 0 2px 10px #11131a22;
  min-height: 30px;
  padding-block: 5px;
}
.end {
  text-align: center;
  margin-top: 24px;
}
</style>
