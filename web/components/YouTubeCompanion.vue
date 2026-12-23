<script setup>
import BrowserPermissions from './BrowserPermissions.vue'
import { ref, watch } from 'vue'
import { useLibrary } from '../useLibrary'
import { Download, Copy } from '@lucide/vue'

const ui = useLibrary()
const scopes = ref([])
const editing = ref(null)
watch(
  () => ui.info.companions,
  (keys) => {
    if (editing.value && !keys.some((key) => key.id === editing.value.id)) editing.value = null
  },
)
function editKey(key) {
  editing.value = { id: key.id, previous: [...key.scopes], scopes: [...key.scopes] }
}
function updateKey() {
  const { id, previous, scopes } = editing.value
  ui.run(async () => {
    await ui.api('/companion/keys/' + id + '/permissions', 'PUT', { previous, scopes })
    editing.value = null
    ui.notice = 'Permissions updated. Retry the action on YouTube with the same key.'
  })
}
const name = ref('')
const issued = ref(null)
const copied = ref('')

function issue() {
  ui.run(async () => {
    issued.value = await ui.api('/companion/keys', 'POST', {
      name: name.value,
      scopes: scopes.value,
    })
    copied.value = ''
    name.value = ''
    scopes.value = []
  })
}

async function copy() {
  const key = issued.value
  try {
    await navigator.clipboard.writeText(key.token)
    if (issued.value === key) copied.value = 'Copied'
  } catch {
    if (issued.value === key) copied.value = 'Select and copy the browser key below.'
  }
}

function revoke(key) {
  if (!confirm('Disconnect ' + key.name + ' from media-recs?')) return
  if (issued.value?.name === key.name) issued.value = null
  ui.change('/companion/keys/' + key.id, 'DELETE')
}
</script>

<template>
  <section aria-labelledby="companion-heading">
    <h3 id="companion-heading">YouTube companion</h3>
    <p>
      Save the video you’re watching directly from YouTube. Keep media-recs running on this
      computer.
    </p>
    <ol>
      <li>
        With a userscript manager such as Tampermonkey or Violentmonkey enabled,
        <a href="/assets/yt-recs.user.js" target="_blank" rel="noopener noreferrer"
          ><Download :size="15" /> Install userscript</a
        >.
      </li>
      <li>Create a browser key below and copy it. Leave all options off for a save-only key.</li>
      <li>
        Reload YouTube. On the home, subscriptions, search and channel pages, hover over a video or
        use Tab to reveal the bookmark at the top left of the thumbnail. On touchscreens, tap it
        directly. On a video page, use <strong>Save to media-recs</strong> or <strong>Rate</strong>.
        Paste the key on the first action.
      </li>
    </ol>
    <details open>
      <summary>Optional browser permissions · {{ scopes.length }} selected</summary>
      <p>
        For one-click ratings, choose Save and rate videos. Enable status access and turn on Hide
        rated videos in the YouTube panel to skip videos you have already rated. Search existing tag
        names lets the companion read matching library tags.
      </p>
      <BrowserPermissions v-model="scopes" />
    </details>
    <p v-if="!scopes.length">Save only. Select permissions above for ratings and other actions.</p>
    <form class="actions" @submit.prevent="issue">
      <input
        aria-label="Browser name"
        required
        maxlength="80"
        placeholder="Browser name, e.g. Firefox"
        v-model.trim="name"
      />
      <button :disabled="!name">Create browser key</button>
    </form>
    <div v-if="issued">
      <p>
        Copy this key for {{ issued.name }} now. You can’t view it again after closing this panel.
      </p>
      <div class="actions">
        <input
          readonly
          aria-label="Browser key"
          :value="issued.token"
          @focus="$event.target.select()"
        />
        <button @click="copy"><Copy />Copy key</button>
        <button @click="issued = null">Hide key</button>
      </div>
      <p role="status" v-if="copied">{{ copied }}</p>
    </div>
    <section v-for="key in ui.info.companions" :key="key.id" :aria-label="key.name">
      <div class="actions">
        {{ key.name }} · {{ key.created }} UTC · {{ key.scopes?.join(', ') || 'Save only' }}
        <button @click="editKey(key)" :disabled="!!editing">Edit permissions</button>
        <button class="danger" @click="revoke(key)">Revoke browser key</button>
      </div>
      <form v-if="editing?.id === key.id" @submit.prevent="updateKey">
        <BrowserPermissions v-model="editing.scopes" />
        <div class="actions">
          <button class="primary">Save permissions</button>
          <button type="button" @click="editing = null">Cancel</button>
        </div>
      </form>
    </section>
  </section>
</template>
<style scoped>
ol {
  padding-left: 1.35em;
}
li {
  margin: 0.5em 0;
}
a {
  color: var(--good);
  font-weight: 600;
}
</style>
