<script setup>
import { useLibrary } from '../useLibrary'
import { ref, toRefs } from 'vue'
import RatingControls from './RatingControls.vue'
import ItemMetadata from './ItemMetadata.vue'
const ui = useLibrary()
const { info, checked } = toRefs(ui)
defineProps({ item: { type: Object, required: true } })
const editing = ref(false)
const { show } = ui
import { thumbnail as vThumbnail } from '../thumbnail'
function details(item) {
  const m = item.metadata
  return [
    m.channel || m.author,
    m.published,
    m.duration_seconds != null ? Math.ceil(m.duration_seconds / 60) + ' min' : '',
    m.language,
    m.view_count != null ? m.view_count.toLocaleString() + ' views' : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
function removeTag(item, tag) {
  if (confirm('Remove “' + tag + '” from this link?'))
    ui.run(() => ui.api('/items/' + item.id + '/tags?tag=' + encodeURIComponent(tag), 'DELETE'))
}
function membership(item, group, event) {
  const checked = event.target.checked
  event.target.checked = !checked
  ui.run(() => ui.api('/groups/' + group.id + '/' + item.id, checked ? 'POST' : 'DELETE'))
}
function remove(item) {
  if (confirm('Delete this link, rating, comment and tags?\n' + item.url))
    ui.run(async () => {
      await ui.api('/items/' + item.id + '?edit_version=' + item.edit_version, 'DELETE')
      ui.toggle(item, false)
    })
}
</script>
<template>
  <article>
    <input
      type="checkbox"
      :checked="checked.includes(item.id)"
      @change="ui.toggle(item, $event.target.checked)"
      :aria-label="'Select item ' + item.id"
    />
    <img
      v-if="info.settings.automatic && item.youtube_id"
      class="thumbnail"
      alt=""
      v-thumbnail="{ id: item.id, api: ui.api }"
    />
    <div v-else class="icon" :class="item.kind">{{ item.kind === 'video' ? '▶' : '▤' }}</div>
    <div class="entry">
      <small
        >{{ item.source === 'agent' ? item.agent || 'Agent pick' : 'Your link' }} ·
        {{ item.kind === 'video' ? 'YouTube' : 'Web page' }} · {{ item.created + ' UTC' }}</small
      >
      <a :href="item.url" target="_blank" rel="noopener noreferrer"
        >{{ item.title || item.metadata.title || item.url }} ↗</a
      >
      <p v-if="details(item)">{{ details(item) }}</p>
      <p v-if="item.excluded" class="blocked">{{ item.excluded }}</p>
      <ItemMetadata :item="item" />
      <p v-if="item.reason">Agent reason · {{ item.reason }}</p>
      <p class="feedback" v-if="item.user_comment">
        <small>Your comment</small>{{ item.user_comment }}
      </p>
      <div class="tags" v-if="item.tags.length">
        <button
          v-for="tag in item.tags"
          :key="tag"
          @click="removeTag(item, tag)"
          :aria-label="'Remove tag ' + tag"
          title="Remove tag"
        >
          {{ tag }} ×
        </button>
      </div>
      <div class="actions">
        <RatingControls :item="item" />
        <button @click="show('comment', item)">
          {{ item.user_comment ? 'Edit comment' : 'Add comment' }}
        </button>
        <button @click="show('tags', item)">Add tags</button>
        <button @click="editing = !editing">Groups ({{ item.groups.length }})</button>
        <button class="danger" @click="remove(item)">Delete</button>
      </div>
      <div v-if="editing" class="actions">
        <label v-for="g in info.groups" :key="g.id"
          ><input
            type="checkbox"
            :checked="item.groups.includes(g.id)"
            @change="membership(item, g, $event)"
          />{{ g.name }}</label
        >
        <button @click="show('topic')">＋ New group</button>
      </div>
    </div>
  </article>
</template>
