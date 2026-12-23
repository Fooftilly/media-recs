<script setup>
import MusicLookup from './MusicLookup.vue'
import PaperLookup from './PaperLookup.vue'
import BookLookup from './BookLookup.vue'
import ImportReview from './ImportReview.vue'
import IdentityEditor from './IdentityEditor.vue'
import ScreenLookup from './ScreenLookup.vue'
import { isScreen, mediaLabels } from '../media'
import MediaSelect from './MediaSelect.vue'
import TagInput from './TagInput.vue'
import MetadataEditor from './MetadataEditor.vue'
import { X } from '@lucide/vue'
import ChoiceButtons from './ChoiceButtons.vue'
import { useLibrary, ratings } from '../useLibrary'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, toRefs, watch } from 'vue'
import { useEditor } from '../useEditor'
import { useRouter } from 'vue-router'
const ui = useLibrary()
const router = useRouter()
const { error } = toRefs(ui)
const dialog = ref(null)
const {
  mode,
  selected,
  identity,
  comment,
  feedback,
  tagText,
  title,
  mediaType,
  screen,
  generation,
  chooseMatch,
  creator,
  year,
  name,
  raw,
  rating,
  target,
  language,
  fixes,
  transcript,
  possible,
  saving,
  tags,
  urls,
  submit,
  show,
  changed,
} = useEditor(ui, dialog)
const feedbackOptions = computed(() => {
  const specific = ui.info.media_feedback?.[selected.value?.media_type]
  const options = {}
  for (const [heading, values] of Object.entries(ui.info.feedback_options || {}))
    options[heading] = [...values, ...(specific?.[heading] || [])]
  const available = new Set(Object.values(options).flat())
  const previous = (selected.value?.feedback || []).filter((reason) => !available.has(reason))
  if (previous.length) options['Earlier feedback'] = previous
  return options
})
const groups = computed(() => ui.info.groups)
// Refresh the source values without adopting another tab's owner edits or version.
const currentItem = computed(
  () =>
    ui.info.items?.find(
      (row) => row.id === selected.value.id && row.edit_version === selected.value.edit_version,
    ) ?? selected.value,
)
const batch = ref(null)
function resetDialog() {
  error.value = ''
  batch.value = null
}
function saveDraft() {
  if (mode.value !== 'links' || urls.value.length <= 1) return submit()
  batch.value = {
    format: 'links',
    text: urls.value.join('\n'),
    media_type: mediaType.value || null,
    group_id: target.value,
    tags: tags.value,
    rating: rating.value,
  }
  dialog.value.scrollTop = 0
}
function finishBatch(result) {
  ui.page = 1
  dialog.value.close()
  ui.reportHidden(result.ids)
}
function dismiss() {
  if (saving.value || ui.writing) return
  if (!changed() || confirm('Discard your unsaved changes?')) dialog.value.close()
}
// Browsers can close a dialog on a repeated Escape without a cancelable event.
// Focus can be on the page body, so listen on the document while the dialog is open.
function dismissOnEscape(event) {
  if (event.key !== 'Escape' || !dialog.value?.open) return
  if (event.defaultPrevented || event.isComposing) return
  event.preventDefault()
  dismiss()
}
onMounted(() => document.addEventListener('keydown', dismissOnEscape))
onBeforeUnmount(() => document.removeEventListener('keydown', dismissOnEscape))
watch(saving, (busy) => {
  if (!busy) nextTick(() => ui.focus?.restore())
})
const warning = ref(null)
// The form can be longer than the dialog, so bring the answer into view.
watch(warning, (element) => element?.scrollIntoView({ block: 'end' }))
function openSaved(row) {
  if (!confirm('Discard this new item and open the saved one?')) return
  dialog.value.close()
  router.push('/item/' + row.id)
}
defineExpose({ show })
</script>
<template>
  <dialog
    ref="dialog"
    :class="{ details: mode === 'edit' || !!batch }"
    aria-labelledby="editor-heading"
    @cancel.prevent="dismiss"
    @close="resetDialog"
  >
    <template v-if="batch">
      <h2 id="editor-heading">Add media</h2>
      <p v-if="error" role="alert">{{ error }}</p>
      <ImportReview :source="batch" :api="ui.api" @cancel="batch = null" @done="finishBatch" />
    </template>
    <form v-else @submit.prevent="saveDraft">
      <fieldset :disabled="saving">
        <button type="button" class="icon close" aria-label="Close dialog" @click="dismiss">
          <X />
        </button>
        <template v-if="mode === 'edit'">
          <h2 id="editor-heading">Edit details</h2>
        </template>
        <template v-else-if="mode === 'transcript'">
          <h2 id="editor-heading">Saved transcript</h2>
          <p class="feedback">
            {{
              transcript ||
              'No transcript saved. Fetching contacts YouTube and shares the saved text with connected agents.'
            }}
          </p>
          <label>Caption language code<input v-model="language" required maxlength="20" /></label>
        </template>
        <template v-else-if="mode === 'links'">
          <h2 id="editor-heading">Add media</h2>
          <label
            >One YouTube or web address per line (up to 200). Leave blank for a title only.
            <textarea v-model="raw" rows="2" placeholder="https://…"></textarea>
          </label>
          <label v-if="urls.length <= 1"
            >Title or topic {{ urls.length ? '(optional)' : '(required)' }}
            <input v-model="title" :required="!urls.length" maxlength="250" />
          </label>
        </template>
        <template v-if="mode === 'links' || mode === 'edit'">
          <MediaSelect v-model="mediaType" :required="mode === 'edit' || !urls.length" />
          <div class="media-credits" v-if="mode === 'edit' || urls.length <= 1">
            <label
              >Creator<input
                v-model.trim="creator"
                placeholder="Author, director, artist…"
                maxlength="200"
            /></label>
            <label>Year<input type="number" v-model.number="year" min="1" max="9999" /></label>
          </div>
          <MusicLookup
            v-if="
              (mediaType === 'music' || identity.music) && (mode === 'edit' || urls.length <= 1)
            "
            :key="'music-' + generation"
            :enabled="mediaType === 'music'"
            v-model="identity"
            v-model:title="title"
            v-model:creator="creator"
            v-model:year="year"
          />
          <PaperLookup
            v-if="
              (mediaType === 'paper' || identity.paper) && (mode === 'edit' || urls.length <= 1)
            "
            :key="'paper-' + generation"
            :enabled="mediaType === 'paper'"
            :original="(mode === 'edit' ? selected.url : urls[0]) || ''"
            v-model="identity"
            v-model:title="title"
            v-model:creator="creator"
            v-model:year="year"
          />
          <BookLookup
            v-if="(mediaType === 'book' || identity.book) && (mode === 'edit' || urls.length <= 1)"
            :key="'book-' + generation"
            :enabled="mediaType === 'book'"
            v-model="identity"
            v-model:title="title"
            v-model:creator="creator"
            v-model:year="year"
          />
          <IdentityEditor
            v-if="mode === 'edit' || urls.length <= 1"
            :key="generation"
            v-model="identity"
            :media-type="mediaType"
            :original="mode === 'edit' ? !!selected.url : !!urls.length"
          />
          <MetadataEditor
            v-if="mode === 'edit'"
            :key="generation + mediaType"
            :matched="!!screen"
            :item="currentItem"
            :media-type="mediaType"
            v-model:title="title"
            v-model:fixes="fixes"
          />
          <ScreenLookup
            v-if="isScreen(mediaType) && (mode === 'edit' || urls.length <= 1)"
            :key="'lookup-' + generation + mediaType"
            :type="mediaType"
            :fallback="selected?.metadata?.title || ''"
            :screen="screen"
            :title="title"
            @choose="chooseMatch"
          />
        </template>
        <template v-if="mode === 'links'">
          <ChoiceButtons
            v-model="rating"
            label="Rating"
            show-label
            :options="[{ id: null, label: 'Unrated' }, ...ratings]"
          />
          <ChoiceButtons
            class="scroll-choices"
            v-model="target"
            label="Group"
            show-label
            :options="[
              { id: null, label: 'No new group' },
              ...groups.map((g) => ({ id: g.id, label: g.name })),
            ]"
          />
          <p>Save without rating, or choose explicit feedback. Unrated keeps existing ratings.</p>
        </template>
        <template v-else-if="mode === 'comment'">
          <h2 id="editor-heading">Your comment</h2>
          <p>{{ selected.title || selected.metadata.title || selected.url }}</p>
          <div
            v-for="(options, heading) in feedbackOptions"
            :key="heading"
            class="choices"
            role="group"
            :aria-label="heading"
          >
            <span class="caption">{{ heading }}</span>
            <button
              type="button"
              v-for="option in options"
              :key="option"
              :aria-pressed="feedback.includes(option)"
              @click="
                feedback = feedback.includes(option)
                  ? feedback.filter((value) => value !== option)
                  : [...feedback, option]
              "
            >
              {{ option }}
            </button>
          </div>
          <label
            >What should your assistant learn from this link?
            <textarea
              rows="5"
              maxlength="2000"
              v-model="comment"
              placeholder="I liked the topic but prefer shorter, hands-on examples."
            ></textarea>
          </label>
          <p>
            Connected assistants can read your selections and comment even without a rating. Clear
            both and save to remove them.
          </p>
        </template>
        <template v-else-if="mode === 'tags'">
          <h2 id="editor-heading">Add tags</h2>
          <p>{{ selected.title || selected.metadata.title || selected.url }}</p>
        </template>
        <template v-else-if="mode === 'topic' || mode === 'rename'">
          <h2 id="editor-heading">{{ mode === 'rename' ? 'Rename group' : 'New group' }}</h2>
          <label>Topic name<input v-model.trim="name" maxlength="80" required /></label>
        </template>
        <TagInput
          v-if="mode === 'links' || mode === 'tags'"
          caption="Tags, separated by commas"
          v-model="tagText"
          placeholder="Networking, tutorials"
          :exclude="mode === 'tags' ? currentItem.tags : []"
          :required="mode === 'tags'"
        >
          Up to 25 tags, 60 characters each.
          {{ mode === 'links' ? 'Applies to all links.' : '' }}
        </TagInput>
        <p role="alert" v-if="error">{{ error }}</p>
        <div v-if="possible.length" ref="warning" class="possible" role="alert">
          <p>
            <strong>This may already be in your library.</strong> Nothing was saved yet. Open the
            saved item, or save this one separately.
          </p>
          <ul>
            <li v-for="row in possible" :key="row.id">
              <span>{{
                [row.title, mediaLabels[row.media_type], row.credit, row.release_year]
                  .filter(Boolean)
                  .join(' · ')
              }}</span>
              <button type="button" @click="openSaved(row)">Open saved item</button>
            </li>
          </ul>
        </div>
        <div class="actions">
          <button type="button" @click="dismiss">Cancel</button>
          <button class="primary" :disabled="saving || (mode === 'tags' && !tags.length)">
            {{
              {
                edit: 'Save details',
                transcript: 'Fetch transcript',
                rename: 'Rename group',
                links: possible.length
                  ? 'Save separate item'
                  : urls.length > 1
                    ? 'Preview links'
                    : urls.length
                      ? 'Save links'
                      : 'Save work',
                topic: 'Create group',
                comment: 'Save comment',
                tags: 'Save tags',
              }[mode]
            }}
          </button>
        </div>
      </fieldset>
    </form>
  </dialog>
</template>
<style scoped>
.possible {
  margin-top: 16px;
  /* The dialog actions stay on top of the scrolled form. */
  scroll-margin-bottom: 96px;
  padding: 12px 16px;
  border: 1px solid;
  border-radius: 12px;
}
.possible span,
.possible button {
  color: var(--text);
}
.possible p {
  margin: 0;
}
.possible ul {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}
.possible li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 0;
}
.possible li span {
  flex: 1 1 200px;
  overflow-wrap: anywhere;
}
</style>
