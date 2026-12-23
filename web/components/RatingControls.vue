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
import { completedLabel, itemTitle } from '../media'
import { useLibrary, ratings } from '../useLibrary'
const ui = useLibrary()
const props = defineProps({ item: { type: Object, required: true } })
const icons = { like: ThumbsUp, neutral: Meh, dislike: ThumbsDown }
const statuses = [
  { value: 'pending', label: 'Pending', icon: Clock },
  { value: 'in_progress', label: 'In progress', icon: CirclePlay },
  { value: 'watched', label: 'Watched', icon: CircleCheck },
  { value: 'dismissed', label: 'Dismissed', icon: CircleMinus },
]
const statusLabel = (s) => (s.value === 'watched' ? completedLabel(props.item.media_type) : s.label)
// The change can remove the item from the current view, so name it and offer Undo.
function save(message, path, method, body) {
  const { id, edit_version } = props.item
  const change = '“' + itemTitle(props.item) + '” ' + message
  return ui.run(async () => {
    const result = await ui.api(path, method, body(id, edit_version))
    if (result?.undo_id) ui.changeUndo = { id: result.undo_id, message: change, label: change }
  })
}
function rate(rating) {
  const cleared = props.item.rating === rating.id
  return save(
    cleared ? 'is unrated again' : 'rated ' + rating.label,
    '/items/' + props.item.id,
    'PATCH',
    (id, edit_version) => ({ edit_version, rating: cleared ? null : rating.id }),
  )
}
const bulk = (action, value) => (id, version) => ({
  ids: [id],
  versions: { [id]: version },
  action,
  value,
})
function toggleFavorite() {
  const { favorite } = props.item
  return save(
    favorite ? 'removed from Favorites' : 'added to Favorites',
    '/bulk',
    'POST',
    bulk('favorite', favorite ? 'clear' : 'set'),
  )
}
function setStatus(status) {
  if (status.value === props.item.status) return
  return save('marked ' + statusLabel(status), '/bulk', 'POST', bulk('status', status.value))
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
        @click="rate(r)"
      >
        <component :is="icons[r.id]" />
      </button>
    </div>
    <button
      aria-label="Favorite"
      :title="item.favorite ? 'Remove from Favorites' : 'Add to Favorites'"
      :aria-pressed="!!item.favorite"
      @click="toggleFavorite"
    >
      <Star :fill="item.favorite ? 'currentColor' : 'none'" />
    </button>
    <div class="statuses" role="group" aria-label="Status">
      <button
        v-for="s in statuses"
        :key="s.value"
        :title="statusLabel(s)"
        :aria-label="statusLabel(s)"
        :aria-pressed="item.status === s.value"
        @click="setStatus(s)"
      >
        <component :is="s.icon" /><span v-if="item.status === s.value">{{ statusLabel(s) }}</span>
      </button>
    </div>
  </div>
</template>
