<script setup>
import { ref } from 'vue'
import { useLibrary } from '../useLibrary'
import { Download, Copy } from '@lucide/vue'

const ui = useLibrary()
const scopes = ref([])
const permissions = {
  status: 'Check saved and rated status',
  tag_suggestions: 'Search existing tag names',
  details: 'Read rating and comment',
  rate: 'Save and rate videos',
  tag: 'Add tags',
  group: 'Add to existing groups',
  progress: 'Read and write playback position',
  watched: 'Mark pending videos watched and clear playback on completion',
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
        Reload YouTube. Click <strong>Save to media-recs</strong> to save or
        <strong>Rate</strong> to open the panel. Paste the key on the first action.
      </li>
    </ol>
    <details>
      <summary>Optional browser permissions · {{ scopes.length }} selected</summary>
      <p>
        For one-click ratings, choose Save and rate videos. Enable status access and turn on Hide
        rated videos in the YouTube panel to skip videos you have already rated. Search existing tag
        names lets the companion read matching library tags.
      </p>
      <div class="actions">
        <button type="button" @click="scopes = ['rate', 'status']">Quick ratings</button
        ><button type="button" @click="scopes = []">Save only</button>
      </div>
      <div class="grid">
        <label v-for="(label, scope) in permissions" :key="scope"
          ><input type="checkbox" v-model="scopes" :value="scope" />{{ label }}</label
        >
      </div>
    </details>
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
    <div class="actions" v-for="key in ui.info.companions" :key="key.id">
      {{ key.name }} · {{ key.created }} UTC · {{ key.scopes?.join(', ') || 'Save only' }}
      <button class="danger" @click="revoke(key)">Revoke browser key</button>
    </div>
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
  color: #116448;
  font-weight: 600;
}
</style>
