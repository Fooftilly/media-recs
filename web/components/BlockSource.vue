<script setup>
import { computed } from 'vue'
import { channelIdPattern } from '../media'
import { useLibrary } from '../useLibrary'

const props = defineProps({ kind: { type: String, required: true }, value: String })
const ui = useLibrary()
const missingId = computed(() => props.kind === 'channel' && !channelIdPattern.test(props.value))
const blocked = computed(() =>
  ui.info.rules?.some(
    (r) =>
      r.kind === props.kind &&
      r.preference === 'exclude' &&
      (r.value === props.value || (r.kind === 'site' && props.value?.endsWith('.' + r.value))),
  ),
)
function block() {
  const { kind, value } = props
  const target = kind === 'site' ? value + ' and its subdomains' : 'YouTube channel ' + value
  if (
    confirm(
      'Block future recommendations from ' +
        target +
        '? Saved items will stay in your library. Remove the rule in Preferences to unblock.',
    )
  ) {
    ui.change('/rules', 'POST', { kind, value, preference: 'exclude' })
  }
}
</script>
<template>
  <small v-if="missingId"
    >Channel ID unavailable. Refresh metadata to enable channel blocking.</small
  >
  <small v-else-if="blocked">Blocked in Preferences</small>
  <button v-else-if="value" type="button" :disabled="ui.writing" @click="block">
    {{ kind === 'channel' ? 'Block channel' : 'Block site' }}
  </button>
</template>
