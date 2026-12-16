<script setup>
import { useReport } from '../useReport'
import { useLibrary } from '../useLibrary'
const props = defineProps({ item: Number, other: Number })
const emit = defineEmits(['done'])
const ui = useLibrary()
const path = () => '/items/' + props.item + '/merge/' + props.other
const { data, error } = useReport(path)
function merge() {
  const review = data.value.review
  const url = path()
  ui.run(async () => {
    await ui.api(url, 'POST', { review })
    ui.notice = 'Merged. Undo is available in the recycle bin.'
    emit('done')
  })
}
</script>
<template>
  <p v-if="error" role="alert">{{ error }}</p>
  <p v-else-if="!data" role="status">Comparing records…</p>
  <template v-else>
    <div class="compare">
      <section v-for="side in [data.keep, data.drop]" :key="side.id">
        <strong
          >{{ side.id === item ? 'Keep' : 'Combine' }} #{{ side.id }} ·
          {{ side.title || side.url }}</strong
        >
        <p>
          {{ side.media_type }} · {{ side.creator }} {{ side.year }} · {{ side.source }}
          {{ side.agent }} {{ side.session_id ? '· session ' + side.session_id : '' }}
        </p>
        <p>{{ side.url || side.youtube_id }} {{ side.provider }} {{ side.provider_id }}</p>
        <template v-for="(value, key) in side.identity" :key="key">
          <p v-if="key !== 'sources' && key !== 'book' && key !== 'paper'">
            {{ key.replaceAll('_', ' ') }} · {{ value }}
          </p>
        </template>
        <p v-for="source in side.identity.sources" :key="source.url">
          {{ source.role.replace('_', ' ') }} · {{ source.url }}
          {{ source.primary ? ' · Primary' : '' }}
        </p>
        <p>
          {{ side.rating || 'Unrated' }} · {{ side.status }}
          {{ side.favorite ? '· Favorite' : '' }} · {{ side.episodes }} episodes
        </p>
        <p v-if="side.progress">
          {{ side.progress.position }} {{ side.progress.unit }} {{ side.progress.edition }}
        </p>
        <p>{{ side.comment }} {{ side.feedback.join(', ') }}</p>
        <p>{{ side.tags }} tags · {{ side.groups }} groups · Queue {{ side.queue ?? '—' }}</p>
      </section>
    </div>
    <p v-if="data.conflict" role="alert">{{ data.conflict }}</p>
    <template v-else>
      <p>
        Confirm these are the same work and edition. Keep this title and its source metadata.
        Combine links, tags, groups and compatible feedback. Keep the earlier queue position. The
        second record moves to the recycle bin.
      </p>
      <button :disabled="ui.writing" @click="merge">Confirm merge into #{{ item }}</button>
    </template>
  </template>
</template>
<style scoped>
.compare {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 10px;
  margin-top: 10px;
}
section {
  border: 1px solid currentColor;
  padding: 10px;
  border-radius: 10px;
  overflow-wrap: anywhere;
  min-width: 0;
}
</style>
