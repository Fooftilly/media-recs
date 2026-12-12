<script setup>
import { ref } from 'vue'
import { useLibrary } from '../useLibrary'
import { Download, Copy } from '@lucide/vue'

const ui = useLibrary()
const name = ref('')
const issued = ref(null)
const copied = ref('')

function issue() {
  ui.run(async () => {
    issued.value = await ui.api('/companion/keys', 'POST', { name: name.value })
    copied.value = ''
    name.value = ''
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
  if (!confirm('Disconnect ' + key.name + ' from yt-recs?')) return
  if (issued.value?.name === key.name) issued.value = null
  ui.change('/companion/keys/' + key.id, 'DELETE')
}
</script>

<template>
  <section aria-labelledby="companion-heading">
    <h3 id="companion-heading">YouTube companion</h3>
    <p>
      Save the video you’re watching directly from YouTube. Keep yt-recs running on this computer.
    </p>
    <ol>
      <li>
        With a userscript manager such as Tampermonkey or Violentmonkey enabled,
        <a href="/assets/yt-recs.user.js" target="_blank" rel="noopener noreferrer"
          ><Download :size="15" /> Install userscript</a
        >.
      </li>
      <li>Create a browser key below and copy it. This key can only add videos.</li>
      <li>
        Reload YouTube, click <strong>Save to yt-recs</strong> on a video and paste the key once.
      </li>
    </ol>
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
      {{ key.name }} · {{ key.created }} UTC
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
