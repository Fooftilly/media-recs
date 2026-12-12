<script setup>
import { useLibrary } from '../useLibrary'
import { ref, toRefs } from 'vue'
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
</script>
<template>
  <h2>Agent access</h2>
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
