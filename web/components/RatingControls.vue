<script setup>
import {
  Star,
  ThumbsUp,
  Meh,
  ThumbsDown,
  Clock,
  CircleCheck,
  CircleMinus,
  CirclePlay,
} from '@lucide/vue'
import { completedLabel } from '../media'
import { useLibrary, ratings } from '../useLibrary'
const ui = useLibrary()
defineProps({ item: { type: Object, required: true } })
const icons = { like: ThumbsUp, neutral: Meh, dislike: ThumbsDown }
const statuses = [
  { value: 'pending', label: 'Pending', icon: Clock },
  { value: 'in_progress', label: 'In progress', icon: CirclePlay },
  { value: 'watched', label: 'Watched', icon: CircleCheck },
  { value: 'dismissed', label: 'Dismissed', icon: CircleMinus },
]
function rate(item, id) {
  ui.run(() =>
    ui.api('/items/' + item.id, 'PATCH', {
      edit_version: item.edit_version,
      rating: item.rating === id ? null : id,
    }),
  )
}
function toggleFavorite(item) {
  return ui.change('/bulk', 'POST', {
    ids: [item.id],
    versions: { [item.id]: item.edit_version },
    action: 'favorite',
    value: item.favorite ? 'clear' : 'set',
  })
}
function setStatus(item, value) {
  if (value === item.status) return
  return ui.change('/bulk', 'POST', {
    ids: [item.id],
    versions: { [item.id]: item.edit_version },
    action: 'status',
    value,
  })
}
</script>
<template>
  <div class="rating-strip">
    <div class="ratings" role="group" aria-label="Rating">
      <button
        v-for="r in ratings"
        :key="r.id"
        :class="r.id"
        :title="r.label"
        :aria-label="r.label"
        :aria-pressed="item.rating === r.id"
        @click="rate(item, r.id)"
      >
        <component :is="icons[r.id]" />
      </button>
    </div>
    <button
      aria-label="Favorite"
      :title="item.favorite ? 'Remove from Favorites' : 'Add to Favorites'"
      :aria-pressed="!!item.favorite"
      @click="toggleFavorite(item)"
    >
      <Star :fill="item.favorite ? 'currentColor' : 'none'" />
    </button>
    <div class="statuses" role="group" aria-label="Status">
      <button
        v-for="s in statuses"
        :key="s.value"
        :title="s.value === 'watched' ? completedLabel(item.media_type) : s.label"
        :aria-label="s.value === 'watched' ? completedLabel(item.media_type) : s.label"
        :aria-pressed="item.status === s.value"
        @click="setStatus(item, s.value)"
      >
        <component :is="s.icon" /><span v-if="item.status === s.value">{{
          s.value === 'watched' ? completedLabel(item.media_type) : s.label
        }}</span>
      </button>
    </div>
  </div>
</template>
