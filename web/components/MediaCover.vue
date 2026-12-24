<script setup>
import { computed } from 'vue'
import { mediaLabels, isScreen, duration, itemTitle } from '../media'
import {
  FileText,
  Play,
  Check,
  BookOpen,
  Music,
  GraduationCap,
  Film,
  Tv,
  Headphones,
} from '@lucide/vue'
import { useLibrary } from '../useLibrary'
import { thumbnail as vThumbnail } from '../thumbnail'
const icons = {
  book: BookOpen,
  paper: FileText,
  article: FileText,
  online_text: FileText,
  music: Music,
  course: GraduationCap,
  film: Film,
  documentary: Film,
  tv_show: Tv,
  podcast: Headphones,
  video: Play,
}
const ui = useLibrary()
const props = defineProps({ detail: Boolean, item: { type: Object, required: true } })
const poster = computed(
  () =>
    (props.item.identity?.music &&
      props.item.identity.music.entity !== 'recording' &&
      (props.item.identity.music.release_id || props.item.identity.music.mbid)) ||
    props.item.identity?.book?.cover_id ||
    props.item.screen?.poster_path ||
    props.item.screen?.tvmaze_poster ||
    props.item.screen?.commons_file,
)
const image = computed(
  () =>
    poster.value ||
    props.item.youtube_id ||
    (props.item.url && props.item.metadata.thumbnail) ||
    undefined,
)
const original = computed(() => props.item.primary_url || props.item.url)
// The thumbnail opens the original link. A work without one opens its item page.
const link = computed(() => {
  if (ui.checked.length) return {}
  if (original.value) return { href: original.value, target: '_blank', rel: 'noopener noreferrer' }
  return props.detail ? {} : { href: '#/item/' + props.item.id }
})
function selectOrOpen(event) {
  if (!ui.checked.length) return
  event.preventDefault()
  ui.toggle(props.item, !ui.checked.includes(props.item.id))
}
function domain(url) {
  return new URL(url).hostname.replace(/^www\./, '')
}
</script>
<template>
  <div class="cover" :style="{ '--hue': [214, 163, 259, 16, 193, 327][item.id % 6] }">
    <a
      class="preview"
      @click="selectOrOpen"
      v-bind="link"
      :aria-hidden="ui.checked.length ? 'true' : undefined"
      tabindex="-1"
    >
      <span v-if="link.href" class="visually-hidden"
        >{{ original ? 'Original link: ' : '' }}{{ itemTitle(item) }}</span
      >
      <div class="art">
        <template v-if="item.youtube_id"><Play fill="currentColor" /></template>
        <template v-else
          ><component :is="icons[item.media_type] || FileText" /><span>{{
            item.url ? domain(item.url) : item.creator || item.title
          }}</span></template
        >
      </div>
      <img
        v-if="ui.info.settings.automatic && image"
        :key="image"
        :class="{ poster: !!poster }"
        class="thumbnail"
        alt=""
        v-thumbnail="{ id: item.id, api: ui.api, preview: !poster && !item.youtube_id }"
      />
      <span class="stamp" v-if="isScreen(item.media_type)"
        >{{ mediaLabels[item.media_type]
        }}<template v-if="item.screen?.runtime_minutes">
          · {{ item.screen.runtime_minutes }} min</template
        ></span
      >
      <span class="stamp" v-else-if="!item.youtube_id">{{
        mediaLabels[item.media_type] || 'Web page'
      }}</span>
      <span class="stamp" v-else-if="item.metadata.duration_seconds != null">{{
        duration(item.metadata.duration_seconds)
      }}</span>
    </a>
    <label
      v-if="!detail"
      class="choose"
      :title="ui.checked.includes(item.id) ? 'Deselect' : 'Select'"
    >
      <input
        type="checkbox"
        :checked="ui.checked.includes(item.id)"
        @change="ui.toggle(item, $event.target.checked)"
        :aria-label="'Select item ' + item.id"
      />
      <span><Check /></span>
    </label>
  </div>
</template>
