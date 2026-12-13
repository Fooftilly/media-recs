<script setup>
import { computed } from 'vue'
import { channelIdPattern } from '../media'
import { useLibrary } from '../useLibrary'

const props = defineProps({ kind: { type: String, required: true }, value: String, item: Object })
const ui = useLibrary()
const missingId = computed(() => props.kind === 'channel' && !channelIdPattern.test(props.value))
const channelBlocked = computed(
  () =>
    props.kind === 'channel' &&
    ui.info.rules?.some(
      (r) => r.kind === 'channel' && r.preference === 'exclude' && r.value === props.value,
    ),
)
function block() {
  const { kind, value } = props
  const target = kind === 'site' ? value + ' and its subdomains' : 'YouTube channel ' + value
  if (
    confirm(
      'Block future recommendations from ' +
        target +
        (kind === 'channel'
          ? '? Saved videos move to the Blocked videos view.'
          : '? Saved items stay in your library.') +
        ' Remove the rule in Preferences to unblock.',
    )
  ) {
    ui.change('/rules', 'POST', { kind, value, preference: 'exclude' })
  }
}
</script>
<template>
  <small v-if="missingId"
    >Channel ID unavailable.
    <button v-if="item" @click="ui.show('edit', item)">Add channel ID</button
    ><span v-else>Refresh metadata to enable channel blocking.</span></small
  >
  <small v-else-if="channelBlocked">Blocked in Preferences</small>
  <button v-else-if="value" type="button" :disabled="ui.writing" @click="block">
    {{ kind === 'channel' ? 'Block channel' : 'Block site' }}
  </button>
</template>
