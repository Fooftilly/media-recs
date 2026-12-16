<script setup>
import { computed } from 'vue'
import ChoiceButtons from './ChoiceButtons.vue'

const identity = defineModel({ required: true })
const props = defineProps({ mediaType: String, original: Boolean })
const units = computed(() => [
  'work',
  'edition',
  'version',
  'release',
  ...({
    music: ['album', 'track'],
    podcast: ['series', 'episode'],
    tv_show: ['series', 'episode'],
    course: ['module'],
  }[props.mediaType] || []),
])
function primary(index) {
  identity.value.sources.forEach((s, i) => {
    s.primary = i === index
  })
}
</script>
<template>
  <details
    class="identity"
    :open="
      !!(
        identity.sources.length ||
        identity.edition ||
        identity.isbn ||
        identity.musicbrainz ||
        identity.doi ||
        identity.openlibrary_work ||
        identity.openlibrary_edition ||
        identity.unit !== 'work'
      )
    "
  >
    <summary>Identity and alternate sources</summary>
    <ChoiceButtons label="Unit" show-label v-model="identity.unit" :options="units" />
    <label
      >Edition or version<input
        v-model.trim="identity.edition"
        maxlength="120"
        placeholder="e.g. 3rd edition, Spanish translation"
    /></label>
    <template
      v-if="
        mediaType === 'book' ||
        identity.isbn ||
        identity.openlibrary_work ||
        identity.openlibrary_edition
      "
    >
      <label>ISBN<input v-model.trim="identity.isbn" maxlength="32" /></label>
      <label
        >Open Library work ID<input v-model.trim="identity.openlibrary_work" placeholder="OL…W"
      /></label>
      <label
        >Open Library edition ID<input
          v-model.trim="identity.openlibrary_edition"
          placeholder="OL…M"
      /></label>
    </template>
    <label v-if="mediaType === 'music' || identity.musicbrainz"
      >MusicBrainz identifier<input
        v-model.trim="identity.musicbrainz"
        placeholder="recording/… or release/…"
        maxlength="50"
        :readonly="!!identity.music"
    /></label>
    <label v-if="mediaType === 'paper' || identity.doi"
      >DOI<input v-model.trim="identity.doi" maxlength="512" placeholder="10.…/…"
    /></label>
    <p v-if="!units.includes(identity.unit)">Choose a unit for this media type.</p>
    <p>
      Use links to the same work and edition. Only the original link supplies automatic metadata.
    </p>
    <button
      v-if="original && identity.sources.length"
      type="button"
      :aria-pressed="!identity.sources.some((s) => s.primary)"
      @click="primary(-1)"
    >
      Use original as primary
    </button>
    <div v-for="(source, index) in identity.sources" :key="index" class="source">
      <label
        >Alternate URL {{ index + 1
        }}<input type="url" required maxlength="2083" v-model.trim="source.url"
      /></label>
      <ChoiceButtons
        :label="'Source type ' + (index + 1)"
        v-model="source.role"
        :options="[
          'catalog',
          'publisher',
          { id: 'full_text', label: 'Full text' },
          'trailer',
          'other',
        ]"
      />
      <div class="actions">
        <button type="button" :aria-pressed="!!source.primary" @click="primary(index)">
          Use as primary
        </button>
        <button type="button" @click="identity.sources.splice(index, 1)">Remove link</button>
      </div>
    </div>
    <button
      type="button"
      :disabled="identity.sources.length >= 8"
      @click="identity.sources.push({ url: '', role: 'catalog' })"
    >
      Add alternate source
    </button>
  </details>
</template>
<style scoped>
.identity {
  margin-block: 12px;
}
summary {
  cursor: pointer;
  font-weight: 600;
}
.source {
  margin-block: 12px;
  padding: 10px;
  border: 1px solid currentColor;
  border-radius: 10px;
}
input {
  width: 100%;
  min-width: 0;
}
</style>
