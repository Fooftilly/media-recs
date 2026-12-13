<script setup>
import { useLibrary } from '../useLibrary'
import { ref, toRefs, onUnmounted } from 'vue'
const ui = useLibrary()
const { info } = toRefs(ui)
const token = ref(''),
  agentName = ref('')
function issue() {
  ui.run(async () => {
    const data = await ui.api('/agents', 'POST', { name: agentName.value })
    token.value = data.token
    agentName.value = ''
  })
}
function revoke(agent) {
  if (!confirm('Revoke access for ' + agent.name + '?')) return
  token.value = ''
  ui.change('/agents/' + agent.id, 'DELETE')
}
const connection = ref({})
const controller = new AbortController()
let timer
async function poll() {
  const { signal } = controller
  try {
    connection.value = await ui.api('/connection', 'GET', undefined, { standalone: true, signal })
  } catch (e) {
    if (!signal.aborted) connection.value = { state: 'Unavailable', error: e.message }
  }
  if (!signal.aborted) timer = setTimeout(poll, 5000)
}
poll()
onUnmounted(() => {
  controller.abort()
  clearTimeout(timer)
})
</script>
<template>
  <h2>Agent access</h2>
  <p>
    Connected assistants can use feedback, edit media details and move items to the recycle bin.
    Only you can restore or permanently delete them. Try “Recommend documentaries about the topics
    in my favorite books. Explain which books informed each pick.”
  </p>
  <h3>ChatGPT tunnel · {{ connection.state }}</h3>
  <p v-if="connection.last_success">
    Last successful poll {{ new Date(connection.last_success * 1000).toLocaleString() }}
  </p>
  <p v-if="connection.error">
    Last error · {{ connection.error }}
    {{ connection.error_at ? new Date(connection.error_at * 1000).toLocaleString() : '' }}
  </p>
  <p v-if="connection.last_operation">
    Latest MCP call · {{ connection.last_operation.operation }} ·
    {{ connection.last_operation.outcome }} · {{ connection.last_operation.created }} UTC
  </p>
  <p v-else-if="connection.last_operation === null">No MCP calls recorded.</p>
  <p v-else>MCP history unavailable.</p>
  <form class="actions" @submit.prevent="issue">
    <input required maxlength="80" placeholder="Unique agent name" v-model="agentName" />
    <button>Issue key</button>
  </form>
  <p v-if="token">
    Copy this key now. It is shown once. <code>{{ token }}</code>
    <button @click="token = ''">Hide</button>
  </p>
  <div v-for="a in info.agents" :key="a.id" class="actions">
    {{ a.name }} · {{ a.created }} UTC <button class="danger" @click="revoke(a)">Revoke</button>
  </div>
  <h3>Latest operations · UTC</h3>
  <p v-for="r in info.history" :key="r.id">
    {{ r.created }} · {{ r.agent }} · {{ r.operation }} · {{ r.outcome }}
  </p>
</template>
