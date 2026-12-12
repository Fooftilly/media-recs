<script setup>
import { useLibrary } from '../useLibrary'
import { toRefs } from 'vue'
import LibraryItem from './LibraryItem.vue'
const ui = useLibrary()
const { info } = toRefs(ui)
</script>
<template>
  <section v-if="!info.total">
    <h2>{{ info.stats.total ? 'No matching links' : 'Start with a few favorites' }}</h2>
    <p>
      {{
        info.stats.total
          ? 'Try a different filter or add links.'
          : 'Add YouTube videos or articles you enjoyed. Dislikes help your assistant narrow down its picks, too.'
      }}
    </p>
    <button @click="ui.show('links')">Add links</button>
  </section>
  <LibraryItem v-for="item in info.items" :key="item.id" :item="item" />
</template>
