<script setup>
import { useLibrary, ratings } from '../useLibrary'
import { computed, ref, toRefs } from 'vue'
import { useEditor } from '../useEditor'
const ui = useLibrary()
const { error } = toRefs(ui)
const dialog = ref(null)
const correctionFields = [
  'title',
  'channel',
  'channel_id',
  'author',
  'description',
  'published',
  'language',
  'duration_seconds',
]
const {
  mode,
  selected,
  comment,
  tagText,
  title,
  name,
  raw,
  rating,
  target,
  language,
  fixes,
  transcript,
  saving,
  tags,
  urls,
  submit,
  show,
} = useEditor(ui, dialog)
const groups = computed(() => ui.info.groups)
defineExpose({ show })
</script>
<template>
  <dialog
    ref="dialog"
    aria-labelledby="editor-heading"
    @cancel="saving && $event.preventDefault()"
    @close="error = ''"
  >
    <form @submit.prevent="submit">
      <fieldset :disabled="saving">
        <template v-if="mode === 'edit'">
          <h2 id="editor-heading">Edit details</h2>
          <label>Library title<input v-model="title" maxlength="250" /></label>
          <p>Corrections override fetched values. Clear a field to use the source again.</p>
          <label v-for="field in correctionFields" :key="field"
            >{{ field }}
            <textarea
              v-if="field === 'description'"
              v-model="fixes[field]"
              maxlength="5000"
            ></textarea>
            <input
              v-else
              v-model="fixes[field]"
              :type="field === 'duration_seconds' ? 'number' : 'text'"
              min="0"
            />
          </label>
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
          <h2 id="editor-heading">Add links</h2>
          <label
            >One YouTube or web address per line (up to 200)
            <textarea v-model="raw" required rows="5" placeholder="https://…"></textarea>
          </label>
          <label v-if="urls.length <= 1"
            >Title or topic (optional)
            <input v-model="title" maxlength="250" />
          </label>
          <label
            >Rating for all links
            <select v-model="rating">
              <option v-for="r in ratings" :key="r.id" :value="r.id">{{ r.label }}</option>
            </select>
          </label>
          <label
            >Group
            <select v-model="target">
              <option :value="null">No new group</option>
              <option v-for="g in groups" :key="g.id" :value="g.id">{{ g.name }}</option>
            </select>
          </label>
          <p>
            Existing links get the selected rating. Automatic lookups follow your metadata settings.
          </p>
        </template>
        <template v-else-if="mode === 'comment'">
          <h2 id="editor-heading">Your comment</h2>
          <p>{{ selected.title || selected.metadata.title || selected.url }}</p>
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
            Connected agents can read this even without a rating. Clear the text and save to remove
            it.
          </p>
        </template>
        <template v-else-if="mode === 'tags'">
          <h2 id="editor-heading">Add tags</h2>
          <p>{{ selected.title || selected.metadata.title || selected.url }}</p>
        </template>
        <template v-else>
          <h2 id="editor-heading">{{ mode === 'rename' ? 'Rename group' : 'New group' }}</h2>
          <label>Topic name<input v-model.trim="name" maxlength="80" required /></label>
        </template>
        <label v-if="mode === 'links' || mode === 'tags'"
          >Tags, separated by commas
          <input
            v-model="tagText"
            placeholder="Networking, tutorials"
            :required="mode === 'tags'"
          />
          <span
            >Up to 25 tags, 60 characters each.
            {{ mode === 'links' ? 'Applies to all links.' : '' }}</span
          >
        </label>
        <p role="alert" v-if="error">{{ error }}</p>
        <div class="actions">
          <button type="button" @click="dialog.close()">Cancel</button>
          <button class="primary" :disabled="saving || (mode === 'tags' && !tags.length)">
            {{
              {
                edit: 'Save details',
                transcript: 'Fetch transcript',
                rename: 'Rename group',
                links: 'Save links',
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
