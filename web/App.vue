<script setup>
import { createLibrary, libraryKey, ratings } from './useLibrary'
import { provide, ref, toRefs } from 'vue'
import FiltersPanel from './components/FiltersPanel.vue'
import PreferencesPanel from './components/PreferencesPanel.vue'
import LibraryTools from './components/LibraryTools.vue'
import MetadataQueue from './components/MetadataQueue.vue'
import AgentAccess from './components/AgentAccess.vue'
import LibraryStats from './components/LibraryStats.vue'
import BulkControls from './components/BulkControls.vue'
import LibraryList from './components/LibraryList.vue'
import EditorDialog from './components/EditorDialog.vue'
const ui = createLibrary()
provide(libraryKey, ui)
const { open, ownerKey, error, writing, filter, group, topic, panel, query, notice, info } =
  toRefs(ui)
const tabs = [{ id: 'all', name: 'All links' }, { id: 'pending', name: 'Unrated' }, ...ratings]
const editor = ref(null)
const { refresh, lock } = ui
function show(...args) {
  editor.value.show(...args)
}
ui.show = show
function deleteGroup() {
  if (confirm('Delete group “' + ui.topic.name + '”? All links will stay in the library.'))
    ui.run(() => ui.api('/groups/' + ui.group, 'DELETE'))
}
</script>
<template>
  <form v-if="!open" class="login" @submit.prevent="refresh()">
    <strong><i>▶</i> yt-recs</strong>
    <h1>Your library</h1>
    <label
      >Paste the owner key printed by the web server.
      <input type="password" required v-model.trim="ownerKey" autofocus autocomplete="off" />
    </label>
    <p role="alert" v-if="error">{{ error }}</p>
    <button class="primary">Open library</button>
  </form>
  <div v-else class="shell">
    <aside :inert="writing">
      <strong><i>▶</i> yt-recs</strong>
      <small>Library</small>
      <button
        v-for="tab in tabs"
        :key="tab.id"
        :class="{ active: filter === tab.id }"
        @click="filter = tab.id"
      >
        {{ tab.name }} <b>{{ info.counts[tab.id] }}</b>
      </button>
      <small>Topics</small>
      <button :class="{ active: group === null }" @click="group = null">All topics</button>
      <button
        v-for="g in info.groups"
        :key="g.id"
        :class="{ active: group === g.id }"
        @click="group = g.id"
      >
        {{ g.name }}
      </button>
      <button @click="show('topic')">＋ New group</button>
      <button class="lock" @click="lock">Lock library</button>
    </aside>
    <main :inert="writing">
      <header>
        <div>
          <small>{{ topic?.name || 'All topics' }}</small>
          <h1>{{ tabs.find((t) => t.id === filter).name }}</h1>
        </div>
        <button class="primary" @click="show('links')">＋ Add links</button>
      </header>
      <nav class="toolbar">
        <button
          v-for="tab in [
            'Filters',
            'Preferences',
            'Library tools',
            'Metadata queue',
            'Agents',
            'Statistics',
          ]"
          :key="tab"
          :aria-pressed="panel === tab"
          @click="panel = panel === tab ? '' : tab"
        >
          {{ tab }}
        </button>
      </nav>
      <div class="panel" v-if="panel">
        <FiltersPanel v-if="panel === 'Filters'" />
        <PreferencesPanel v-if="panel === 'Preferences'" />
        <LibraryTools v-if="panel === 'Library tools'" />
        <MetadataQueue v-if="panel === 'Metadata queue'" />
        <AgentAccess v-if="panel === 'Agents'" />
        <LibraryStats v-if="panel === 'Statistics'" />
      </div>
      <datalist id="saved-tags">
        <option v-for="t in info.tags" :key="t" :value="t"></option>
      </datalist>
      <div class="tools">
        <input
          type="search"
          placeholder="Search links, comments and tags"
          aria-label="Search"
          v-model="query"
        />
        <button @click="refresh()">↻ Refresh</button>
        <button v-if="topic" @click="show('rename', topic)">Rename group</button>
        <button v-if="topic" class="danger" @click="deleteGroup">Delete group</button>
      </div>
      <p v-if="error" role="alert">{{ error }}</p>
      <p role="status" v-if="notice">{{ notice }}</p>
      <BulkControls />
      <LibraryList v-if="ui.pageReady" />
      <p v-else-if="ui.loadingPage" role="status">Loading links…</p>
    </main>
    <EditorDialog ref="editor" />
  </div>
</template>
