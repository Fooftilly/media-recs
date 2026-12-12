<script setup>
import {
  Library,
  History,
  Heart,
  CircleDashed,
  ThumbsUp,
  ThumbsDown,
  Meh,
  Folder,
  FolderOpen,
  Folders,
  Plus,
  SlidersHorizontal,
  HardDrive,
  ChartColumn,
  Bot,
  Settings2,
} from '@lucide/vue'
import { useLibrary, libraryTabs } from '../useLibrary'
const ui = useLibrary()
const icons = {
  all: Library,
  pending: CircleDashed,
  like: ThumbsUp,
  neutral: Meh,
  dislike: ThumbsDown,
}
const panels = [
  ['Taste', Heart],
  ['Sessions', History],
  ['Preferences', SlidersHorizontal],
  ['Library tools', Settings2],
  ['Metadata queue', HardDrive],
  ['Agents', Bot],
  ['Statistics', ChartColumn],
]
const emit = defineEmits(['navigate'])
function navigate(key, value) {
  ui[key] = value
  emit('navigate')
}
</script>
<template>
  <aside id="navigation">
    <nav aria-label="Library">
      <button
        v-for="tab in libraryTabs"
        :key="tab.id"
        :aria-pressed="ui.filter === tab.id"
        @click="navigate('filter', tab.id)"
      >
        <component :is="icons[tab.id]" />{{ tab.name }} <b>{{ ui.info.counts[tab.id] }}</b>
      </button>
    </nav>
    <nav aria-label="Topics">
      <h2>Topics</h2>
      <button :aria-pressed="ui.group === null" @click="navigate('group', null)">
        <Folders />All topics
      </button>
      <button :aria-pressed="ui.group === 'ungrouped'" @click="navigate('group', 'ungrouped')">
        <FolderOpen />Ungrouped
      </button>
      <button
        v-for="g in ui.info.groups"
        :key="g.id"
        :aria-pressed="ui.group === g.id"
        @click="navigate('group', g.id)"
      >
        <Folder />{{ g.name }}{{ g.name.toLowerCase() === 'ungrouped' ? ' (group)' : '' }}
      </button>
      <button @click="ui.show('topic')"><Plus />New group</button>
    </nav>
    <nav aria-label="Manage">
      <h2>Manage</h2>
      <button
        v-for="[name, icon] in panels"
        :key="name"
        :aria-pressed="ui.panel === name"
        @click="navigate('panel', ui.panel === name ? '' : name)"
      >
        <component :is="icon" />{{ name }}
      </button>
    </nav>
  </aside>
</template>
