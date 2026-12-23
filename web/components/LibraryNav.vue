<script setup>
import {
  Library,
  Ban,
  Compass,
  ListVideo,
  Bookmark,
  CirclePlay,
  ListFilter,
  History,
  Heart,
  Star,
  CircleDashed,
  ThumbsUp,
  ThumbsDown,
  Meh,
  Folder,
  FolderOpen,
  Folders,
  Plus,
  FolderCog,
  FolderSearch,
  UserCog,
  HardDrive,
  ChartColumn,
  Bot,
  Settings2,
} from '@lucide/vue'
import { applyPageFilters, applyView, useLibrary, libraryTabs } from '../useLibrary'
const ui = useLibrary()
const icons = {
  all: Library,
  pending: CircleDashed,
  like: ThumbsUp,
  neutral: Meh,
  dislike: ThumbsDown,
}
const recommendations = [
  ['Discovery', Compass],
  ['Taste', Heart],
  ['Sessions', History],
]
const panels = [
  ['Organize', FolderCog],
  ['Preferences', UserCog],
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
function shortcut(filters) {
  applyPageFilters(ui, filters)
  emit('navigate')
}
function open(view) {
  ui.run(async () => {
    const spec = await ui.api('/views/' + view.id)
    if (typeof spec.group_id === 'number' && !ui.info.groups.some((g) => g.id === spec.group_id))
      throw Error('This view references a deleted group.')
    applyView(ui, spec)
    ui.activeView = view.id
    emit('navigate')
  })
}
function forget(view) {
  if (confirm('Remove shortcut “' + view.name + '”?')) ui.change('/views/' + view.id, 'DELETE')
}
</script>
<template>
  <aside id="navigation">
    <nav aria-label="Library">
      <h2>Library</h2>
      <button
        v-for="tab in libraryTabs"
        :key="tab.id"
        :aria-pressed="ui.filter === tab.id"
        @click="navigate('filter', tab.id)"
      >
        <component :is="icons[tab.id]" />{{
          tab.id === 'all' && ui.filters.media_type ? 'All ratings' : tab.name
        }}
        <b>{{ ui.info.counts[tab.id] }}</b>
      </button>
      <button
        :aria-pressed="!!ui.filters.favorite"
        @click="shortcut(ui.filters.favorite ? {} : { favorite: true })"
      >
        <Star />Favorites
      </button>
    </nav>
    <nav aria-label="Continue">
      <h2>Continue</h2>
      <button
        :aria-pressed="!!ui.filters.continue_view"
        @click="shortcut({ continue_view: 'next' })"
      >
        <ListVideo />Continue
      </button>
      <button
        :aria-pressed="ui.filters.status === 'in_progress'"
        @click="shortcut(ui.filters.status === 'in_progress' ? {} : { status: 'in_progress' })"
      >
        <CirclePlay />In progress
      </button>
      <button :aria-pressed="!!ui.filters.later" @click="shortcut({ later: true })">
        <Bookmark />Save for later <b>{{ ui.info.later || 0 }}</b>
      </button>
      <button
        :aria-pressed="!!ui.filters.blocked"
        @click="shortcut(ui.filters.blocked ? {} : { blocked: true })"
      >
        <Ban />Blocked videos
      </button>
      <div v-for="view in ui.info.views" :key="view.id" class="shortcut">
        <button @click="open(view)">
          <component :is="view.kind === 'smart' ? FolderSearch : ListFilter" />{{ view.name }}
        </button>
        <button :aria-label="'Remove shortcut ' + view.name" @click="forget(view)">×</button>
      </div>
    </nav>
    <nav aria-label="Recommendations">
      <h2>Recommendations</h2>
      <button
        v-for="[name, icon] in recommendations"
        :key="name"
        :aria-pressed="ui.panel === name"
        @click="navigate('panel', ui.panel === name ? '' : name)"
      >
        <component :is="icon" />{{ name }}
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
      <h2>Settings</h2>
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
<style scoped>
.shortcut {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
}
.shortcut button {
  overflow-wrap: anywhere;
}
</style>
