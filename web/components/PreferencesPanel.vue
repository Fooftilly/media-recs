<script setup>
import ChoiceButtons from './ChoiceButtons.vue'
import { channelIdPattern } from '../media'
import { useLibrary } from '../useLibrary'
import { reactive } from 'vue'
const ui = useLibrary()
const rule = reactive({ kind: 'topic', preference: 'exclude', value: '' })
const hints = {
  topic: 'Topic phrase',
  video: 'YouTube video URL or ID',
  channel: 'YouTube channel ID',
  site: 'Domain or website URL',
  creator: 'Exact creator name',
}
function changeKind(kind) {
  if (rule.kind !== kind) Object.assign(rule, { kind, preference: 'exclude', value: '' })
}
function saveRule() {
  const { kind, preference, value } = rule
  ui.run(async () => {
    await ui.api('/rules', 'POST', {
      kind: kind === 'creator' ? 'channel' : kind,
      preference,
      value,
    })
    if (rule.kind === kind && rule.value === value) rule.value = ''
  })
}
</script>
<template>
  <h2>Recommendation rules</h2>
  <p>
    Exclusions block future agent picks. Channel ID blocks hide saved videos under Blocked videos.
    Other exclusions keep items visible.
  </p>
  <form @submit.prevent="saveRule">
    <ChoiceButtons
      label="Rule type"
      :model-value="rule.kind"
      :options="[
        'video',
        { id: 'channel', label: 'Channel ID' },
        'site',
        { id: 'creator', label: 'Creator name' },
        'topic',
      ]"
      @update:model-value="changeKind"
    />
    <p v-if="rule.kind === 'channel'">
      Use the 24-character YouTube ID starting with UC. It stays the same when a channel changes its
      name.
    </p>
    <p v-else-if="rule.kind === 'site'">
      Blocks the domain and its subdomains. Only the host is saved. YouTube link formats share one
      site.
    </p>
    <p v-else-if="rule.kind === 'creator'">
      An exact name can match multiple creators. For YouTube, use Channel ID.
    </p>
    <div class="actions">
      <input
        :aria-label="hints[rule.kind]"
        required
        :placeholder="hints[rule.kind]"
        :pattern="rule.kind === 'channel' ? channelIdPattern.source : undefined"
        :maxlength="rule.kind === 'site' ? 2083 : rule.kind === 'creator' ? 200 : 160"
        v-model.trim="rule.value"
      />
      <ChoiceButtons
        label="Preference"
        v-model="rule.preference"
        :options="
          ['channel', 'creator'].includes(rule.kind) ? ['exclude', 'prefer', 'avoid'] : ['exclude']
        "
      />
      <button class="primary" :disabled="ui.writing">Save rule</button>
    </div>
  </form>
  <div class="actions" v-for="r in ui.info.rules" :key="r.id">
    {{ r.preference }} ·
    {{
      r.kind === 'channel'
        ? channelIdPattern.test(r.value)
          ? 'channel ID'
          : 'creator name'
        : r.kind
    }}
    · {{ r.value }}
    <button @click="ui.change('/rules/' + r.id, 'DELETE')">Remove rule</button>
  </div>
  <h2>Film and TV credits</h2>
  <p>
    <img src="../tmdb.svg" width="52" height="52" alt="The Movie Database" /> This product uses the
    TMDB API but is not endorsed or certified by TMDB.
  </p>
  <p>
    To use TMDB by default, copy your
    <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer"
      >API Read Access Token</a
    >
    and run <code>./start.py --configure-tmdb</code> in a terminal. Use
    <code>./start.py --forget-tmdb-key</code> to remove it.
  </p>
</template>
