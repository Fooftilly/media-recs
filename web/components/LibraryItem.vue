<script setup>
import { mediaGroups, mediaLabels, isScreen, duration, itemTitle } from '../media'
import { applyPageFilters, useLibrary } from '../useLibrary'
import { useDropMenu } from '../dropMenu'
import { Bookmark, MessageSquare, Tag, Folder, X, Plus, Trash2, Pencil } from '@lucide/vue'
import WorkSources from './WorkSources.vue'
import MediaCover from './MediaCover.vue'
import SimilarItems from './SimilarItems.vue'
const similar = ref(false)
import { computed, ref, toRefs } from 'vue'
import RatingControls from './RatingControls.vue'
import BlockSource from './BlockSource.vue'
import WorkProgress from './WorkProgress.vue'
import EpisodeTracker from './EpisodeTracker.vue'
import ItemMetadata from './ItemMetadata.vue'
const ui = useLibrary()
const { info } = toRefs(ui)
const props = defineProps({ detail: Boolean, item: { type: Object, required: true } })
const editing = ref(false)
const more = ref(null)
const { escape, toggled } = useDropMenu(more)
// List rows keep the main actions. The item page shows everything.
const compact = computed(() => !props.detail && ui.view === 'list')
const { show } = ui
function byline(item) {
  if (
    isScreen(item.media_type) ||
    item.identity?.music ||
    item.identity?.book ||
    item.identity?.paper
  )
    return [
      item.identity?.music
        ? {
            recording: 'Recording',
            track: 'Track',
            'release-group': 'Album group',
            release: 'Release',
          }[item.identity.music.entity]
        : mediaLabels[item.media_type],
      item.work_credit || (!item.youtube_id && item.metadata.author) || item.screen?.network,
      item.release_year ||
        item.identity?.music?.year ||
        item.identity?.book?.year ||
        item.identity?.paper?.year ||
        item.screen?.year,
    ]
      .filter(Boolean)
      .join(' · ')
  const m = item.metadata
  return [
    mediaLabels[item.media_type],
    item.creator || (item.youtube_id ? m.channel || m.author || 'YouTube' : m.author || m.channel),
    m.view_count != null ? m.view_count.toLocaleString() + ' views' : '',
    item.release_year || m.published || 'Saved ' + item.created.slice(0, 10),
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
  if (confirm('Move this item to the recycle bin?\n' + (item.url || item.title)))
    ui.recycleItems(
      [item.id],
      { [item.id]: item.edit_version },
      // Leave the page of an item that no longer exists, also in the browser history.
      props.detail ? () => ui.returnToLibrary(false, { replace: true }) : undefined,
    )
}
function later(action) {
  ui.change('/later/' + props.item.id, 'POST', { action, media_type: ui.filters.media_type })
}
function startDrag(e) {
  if (props.detail || !ui.filters.later || ui.writing || !ui.pageReady) return
  ui.draggedLater = props.item.id
  e.dataTransfer.setData('application/x-media-recs', props.item.id)
}
function drop(e) {
  const source = Number(e.dataTransfer.getData('application/x-media-recs'))
  if (!source || source !== ui.draggedLater) return
  ui.draggedLater = null
  if (ui.filters.later && ui.pageReady && !ui.writing && source !== props.item.id)
    ui.change('/later/' + source, 'POST', { action: 'before', target: props.item.id })
}
</script>
<template>
  <article
    :draggable="!detail && !!ui.filters.later && ui.pageReady && !ui.writing"
    @dragstart="startDrag"
    @dragend="ui.draggedLater = null"
    @dragover.prevent
    @drop.prevent="drop"
    :class="{ selected: ui.checked.includes(item.id), compact }"
  >
    <MediaCover :item="item" :detail="detail" />
    <div class="entry">
      <div class="about">
        <h1 v-if="detail">{{ itemTitle(item) }}</h1>
        <a v-else class="title" :href="'#/item/' + item.id">{{ itemTitle(item) }}</a>
        <a
          v-if="item.primary_url || item.url"
          class="source"
          :href="item.primary_url || item.url"
          target="_blank"
          rel="noopener noreferrer"
          >Open source</a
        >
        <WorkSources v-if="detail" :key="item.id" :item="item" />
        <p class="byline">{{ byline(item) }}</p>
        <p v-if="!detail && ui.filters.continue_view" class="resume">
          <strong
            v-if="
              ui.filters.continue_view === 'next' && ui.page === 1 && info.items[0]?.id === item.id
            "
            >Up next ·
          </strong>
          {{ item.queue_position != null ? 'Queued' : 'Saved' }} · {{ item.created.slice(0, 10) }}
          <template v-if="item.playback_seconds > 0">
            · Resume at {{ duration(item.playback_seconds) }}</template
          >
          <template v-if="item.duration_seconds > 0">
            · {{ duration(item.duration_seconds) }}
            {{ item.media_type === 'tv_show' ? 'per episode' : 'total' }}</template
          >
          <template v-if="item.screen?.watched_episodes?.length">
            · Episodes watched: {{ item.screen.watched_episodes.length }}</template
          >
        </p>
      </div>
      <WorkProgress
        v-if="
          (detail || ui.filters.continue_view) &&
          (item.media_type === 'course' || item.media_type in mediaGroups['Books & reading'])
        "
        :key="item.id + '-' + item.media_type"
        :item="item"
      />
      <EpisodeTracker
        v-if="item.media_type === 'tv_show' && item.screen"
        :item="item"
        :key="
          item.id +
          '-' +
          item.screen.provider +
          '-' +
          item.screen.source_id +
          '-' +
          item.screen.locale
        "
      />
      <p v-if="!compact && item.source === 'agent'" class="reason">
        {{ item.agent || 'Agent pick' }} · {{ item.reason }}
      </p>
      <p v-if="item.excluded" class="blocked">{{ item.excluded }}</p>
      <RatingControls :item="item" />
      <p v-if="!compact && item.feedback?.length" class="feedback">
        {{ item.feedback.join(' · ') }}
      </p>
      <p class="feedback" v-if="!compact && item.user_comment">{{ item.user_comment }}</p>
      <div class="tags" v-if="!compact && item.tags.length">
        <span class="tag-chip" v-for="tag in item.tags" :key="tag">
          <button @click="applyPageFilters(ui, { tag })" :aria-label="'Browse tag ' + tag">
            {{ tag }}
          </button>
          <button
            @click="removeTag(item, tag)"
            :aria-label="'Remove tag ' + tag"
            title="Remove tag"
          >
            <X />
          </button>
        </span>
      </div>
      <div class="actions" v-if="!detail && ui.filters.later">
        <button
          v-for="(label, d) in ['Up', 'Down']"
          :key="label"
          :disabled="!ui.pageReady || ui.writing || !(d ? item.later_next : item.later_previous)"
          @click="later(d ? 'down' : 'up')"
        >
          {{ label }}
        </button>
      </div>
      <div class="item-tools">
        <button
          :title="item.later ? 'Remove from saved queue' : 'Save for later'"
          :aria-label="item.later ? 'Remove from saved queue' : 'Save for later'"
          :aria-pressed="!!item.later"
          :disabled="!ui.pageReady || ui.writing"
          @click="later(item.later ? 'remove' : 'add')"
        >
          <Bookmark :fill="item.later ? 'currentColor' : 'none'" /><span>{{
            item.later ? 'Saved' : 'Later'
          }}</span>
        </button>
        <button
          @click="show('comment', item)"
          :title="item.user_comment || item.feedback?.length ? 'Edit comment' : 'Add comment'"
          :aria-label="item.user_comment || item.feedback?.length ? 'Edit comment' : 'Add comment'"
        >
          <MessageSquare /><span>{{
            item.user_comment || item.feedback?.length ? 'Edit comment' : 'Comment'
          }}</span>
        </button>
      </div>
      <component
        :is="detail ? 'div' : 'details'"
        ref="more"
        class="more"
        @toggle="toggled"
        @keydown.esc="escape"
      >
        <summary v-if="!detail">More actions</summary>
        <div class="more-content">
          <div class="item-tools">
            <button aria-label="Edit details" @click="show('edit', item)"><Pencil />Edit</button>
            <button aria-label="Add tags" @click="show('tags', item)"><Tag />Tags</button>
            <button :aria-expanded="editing" @click="editing = !editing">
              <Folder />Groups ({{ item.groups.length }})
            </button>
            <BlockSource
              v-if="item.youtube_id"
              kind="channel"
              :item="item"
              :value="item.metadata.channel_id?.trim()"
            />
            <button
              class="danger"
              title="Move to recycle bin"
              aria-label="Move to recycle bin"
              @click="remove(item)"
            >
              <Trash2 />Move to recycle bin
            </button>
          </div>
          <div v-if="editing" class="actions memberships">
            <label v-for="g in info.groups" :key="g.id">
              <input
                type="checkbox"
                :checked="item.groups.includes(g.id)"
                @change="membership(item, g, $event)"
              />{{ g.name }}
            </label>
            <button @click="show('topic')"><Plus />New group</button>
          </div>
          <ItemMetadata :item="item" />
          <details
            v-if="
              item.evidence &&
              (item.evidence.likes.length ||
                item.evidence.favorites.length ||
                item.evidence.preferences.length ||
                item.evidence.strategy)
            "
          >
            <summary>Why this pick?</summary>
            <p v-if="item.evidence.strategy">Strategy · {{ item.evidence.strategy }}</p>
            <p v-for="row in item.evidence.likes" :key="row.id">
              Liked when suggested · {{ row.title }}
            </p>
            <p v-for="row in item.evidence.favorites" :key="row.id">
              Favorite when suggested · {{ row.title }}
            </p>
            <p v-if="item.evidence.preferences.length">
              Taste fields · {{ item.evidence.preferences.join(', ') }}
            </p>
          </details>
          <details v-if="info.similarity" @toggle="similar = $event.target.open">
            <summary>Find similar</summary>
            <SimilarItems v-if="similar" :item-id="item.id" />
          </details>
        </div>
      </component>
    </div>
  </article>
</template>
<style scoped>
.source {
  display: inline-block;
  padding: 6px 0;
  font-size: 14px;
  color: inherit;
}
.more {
  margin-top: 8px;
  font-size: 14px;
}
.more summary {
  cursor: pointer;
  padding: 6px 0;
  font-weight: 600;
}
h1 {
  overflow-wrap: anywhere;
}
</style>
