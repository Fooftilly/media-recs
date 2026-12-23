<script setup>
import { useLibrary } from '../useLibrary'
const ui = useLibrary()
function revoke(browser) {
  const consequence = browser.current
    ? 'This browser will ask for the owner key again.'
    : 'It will ask for the owner key again.'
  if (confirm('Revoke ' + browser.name + '? ' + consequence))
    ui.change('/browsers/' + browser.id, 'DELETE')
}
</script>
<template>
  <section aria-labelledby="remembered-heading">
    <h3 id="remembered-heading">Remembered browsers</h3>
    <p>
      These browsers open your library without the owner key. Each one stops working 90 days after
      you added it. To add one, choose <strong>Remember this browser</strong> when you sign in.
      <strong>Lock library</strong> revokes the one you are using.
    </p>
    <p v-if="!ui.info.browsers?.length">No remembered browsers.</p>
    <div v-for="browser in ui.info.browsers" :key="browser.id" class="actions">
      <span
        >{{ browser.name }} · {{ browser.created }} UTC<strong v-if="browser.current">
          · This browser</strong
        ></span
      >
      <button
        class="danger"
        :disabled="ui.writing"
        :aria-label="'Revoke ' + browser.name"
        @click="revoke(browser)"
      >
        Revoke
      </button>
    </div>
  </section>
</template>
