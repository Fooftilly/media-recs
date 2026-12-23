<script setup>
import { ref } from 'vue'
import { Download, Copy } from '@lucide/vue'
import { useLibrary } from '../useLibrary'

const ui = useLibrary()
const name = ref('')
const issued = ref(null)
const copied = ref('')

function create() {
  ui.run(async () => {
    issued.value = await ui.api('/capture/keys', 'POST', { name: name.value })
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
    if (issued.value === key) copied.value = 'Select and copy the capture key.'
  }
}
function revoke(key) {
  if (!confirm('Disconnect ' + key.name + ' from browser capture?')) return
  if (issued.value?.name === key.name) issued.value = null
  ui.change('/capture/keys/' + key.id, 'DELETE')
}
</script>
<template>
  <section aria-labelledby="capture-heading">
    <h3 id="capture-heading">Browser capture</h3>
    <p>
      Save an article, book, paper, film, show, album or course from the active tab. For YouTube,
      use the companion below.
    </p>
    <ol>
      <li>
        <a href="/assets/media-capture.zip" download><Download :size="15" /> Download extension</a>
        and unzip it. In Firefox, open <code>about:debugging#/runtime/this-firefox</code> and load
        <code>manifest.json</code> as a temporary add-on until restart. In Chromium, use Developer
        mode → Load unpacked and select the folder.
      </li>
      <li>
        Create a capture key. On a public page, click <strong>Save to media-recs</strong> in the
        browser toolbar and paste the key. Choose whether to keep it in that browser.
      </li>
      <li>
        Check the title, type and possible matches. Add tags and a status if needed. Select
        <strong>Save unrated</strong> for a new item.
      </li>
    </ol>
    <p>
      Opening the paired popup sends the full URL and title to this local app. The key can check for
      matches and add new pages. It cannot edit saved items. To enter a link, title or identifier
      manually, use Add media.
    </p>
    <form class="actions" @submit.prevent="create">
      <input
        aria-label="Capture key name"
        required
        maxlength="80"
        placeholder="Browser, e.g. Firefox laptop"
        v-model.trim="name"
      />
      <button :disabled="!name || ui.writing">Create capture key</button>
    </form>
    <div v-if="issued">
      <p>Copy the key for {{ issued.name }} now. You can’t display it again.</p>
      <div class="actions">
        <input
          readonly
          aria-label="Capture key"
          :value="issued.token"
          @focus="$event.target.select()"
        />
        <button @click="copy"><Copy />Copy capture key</button>
        <button @click="issued = null">Hide capture key</button>
      </div>
      <p v-if="copied" role="status">{{ copied }}</p>
    </div>
    <div class="actions" v-for="key in ui.info.captures" :key="key.id">
      {{ key.name }} · {{ key.created }} UTC
      <button class="danger" :disabled="ui.writing" @click="revoke(key)">Revoke capture key</button>
    </div>
  </section>
</template>
<style scoped>
section {
  overflow-wrap: anywhere;
}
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
