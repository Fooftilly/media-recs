<script setup>
import MediaPages from './components/MediaPages.vue'
import ViewMenu from './components/ViewMenu.vue'
import { mediaPages } from './media'
import { applyView, createLibrary, libraryKey, libraryTabs } from './useLibrary'
import { computed, nextTick, onUnmounted, provide, ref, toRefs, watch } from 'vue'
import {
  Menu,
  Plus,
  Lock,
  Search,
  RefreshCw,
  SlidersHorizontal,
  X,
  LayoutGrid,
  List,
} from '@lucide/vue'
import RememberChoice from './components/RememberChoice.vue'
import LibraryNav from './components/LibraryNav.vue'
import FiltersPanel from './components/FiltersPanel.vue'
import OrganizePanel from './components/OrganizePanel.vue'
import DiscoveryPanel from './components/DiscoveryPanel.vue'
import SessionsPanel from './components/SessionsPanel.vue'
import TastePanel from './components/TastePanel.vue'
import PreferencesPanel from './components/PreferencesPanel.vue'
import LibraryTools from './components/LibraryTools.vue'
import MetadataQueue from './components/MetadataQueue.vue'
import AgentAccess from './components/AgentAccess.vue'
import LibraryStats from './components/LibraryStats.vue'
import BulkControls from './components/BulkControls.vue'
import EditorDialog from './components/EditorDialog.vue'
import ContinuePage from './components/ContinuePage.vue'
import LibraryPager from './components/LibraryPager.vue'
import { useRouter } from 'vue-router'
import { request } from './api'
import { createFocusReturn } from './focus'
const router = useRouter()
const ui = createLibrary(router)
const code = ref('')
const pairing = ref(false)
const remember = ref(false)
function manualSignIn() {
  code.value = ''
  ui.error = ''
  router.replace('/')
}
async function signIn() {
  const control = document.activeElement
  await ui.signIn(remember.value)
  if (ui.open) return
  // The form is disabled during the request, which drops the focus.
  await nextTick()
  if (document.activeElement === document.body) control?.focus()
}
async function pair() {
  if (pairing.value) return
  pairing.value = true
  ui.error = ''
  try {
    const { key } = await request(code.value, '/pair', 'POST', undefined, {
      signal: AbortSignal.timeout(10000),
    })
    if (!key) throw Error('Pairing failed. Restart the desktop launcher.')
    ui.ownerKey = key
    await router.replace('/')
    await ui.signIn(remember.value)
  } catch (e) {
    ui.error = e.status
      ? e.message
      : 'Pairing failed. Restart the desktop launcher or run ./start.py --local.'
  } finally {
    code.value = ''
    pairing.value = false
  }
}
provide(libraryKey, ui)
const { open, ownerKey, error, writing, filter, topic, panel, query, notice, info, view } =
  toRefs(ui)
const panels = {
  Filters: FiltersPanel,
  Sessions: SessionsPanel,
  Organize: OrganizePanel,
  Discovery: DiscoveryPanel,
  Taste: TastePanel,
  Preferences: PreferencesPanel,
  'Library tools': LibraryTools,
  'Metadata queue': MetadataQueue,
  Agents: AgentAccess,
  Statistics: LibraryStats,
}
const filterCount = computed(
  () =>
    Object.keys(ui.filters).filter(
      (k) => k !== 'media_type' && k !== 'continue_view' && ui.filters[k],
    ).length,
)
const sourceFilterKeys = ['live_status', 'captions', 'transcript_text']
const hasSourceFilters = computed(() => sourceFilterKeys.some((key) => ui.filters[key]))
const activePanel = ref(null)
async function reviewSourceFilters() {
  ui.panel = 'Filters'
  await nextTick()
  activePanel.value?.showSourceFilters?.()
}
function clearSourceFilters() {
  const filters = { ...ui.filters }
  for (const key of sourceFilterKeys) delete filters[key]
  ui.filters = filters
}
const tabName = computed(() => libraryTabs.find((tab) => tab.id === ui.filter).name)
const pageName = computed(() => mediaPages[ui.filters.media_type] || tabName.value)
// Keep library names out of the title of a locked page.
watch(
  () => (ui.open ? (ui.detail ? ui.detailTitle : pageName.value) : ''),
  (name) => {
    document.title = name ? name + ' · media-recs' : 'media-recs'
  },
  { immediate: true },
)
const searchBox = ref(null)
function searchOnSlash(event) {
  if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return
  if (event.defaultPrevented || event.isComposing || !searchBox.value || ui.writing) return
  // Checkboxes and file inputs take no text, so the shortcut works from them.
  const typing = 'input:not([type=checkbox],[type=file]),textarea,select,[contenteditable]'
  if (event.target.closest?.(typing + ',.drop-menu[open]')) return
  if (document.querySelector('dialog[open]')) return
  event.preventDefault()
  searchBox.value.focus()
  searchBox.value.select()
}
window.addEventListener('keydown', searchOnSlash)
onUnmounted(() => window.removeEventListener('keydown', searchOnSlash))
const small = window.matchMedia('(max-width: 840px)')
const navigation = ref(!small.matches)
function clearView() {
  delete ui.filters.later
  delete ui.filters.creator
  delete ui.filters.health
}
function resize() {
  navigation.value = !small.matches
}
small.addEventListener('change', resize)
onUnmounted(() => small.removeEventListener('change', resize))
function navigate() {
  if (small.matches) navigation.value = false
  window.scrollTo(0, 0)
}
const editor = ref(null)
ui.focus = createFocusReturn()
ui.show = (...args) => {
  ui.focus.opened()
  editor.value.show(...args)
}
watch(
  () => ui.writing,
  (writing) => {
    if (writing) ui.focus.capture({ follow: true })
    else nextTick(ui.focus.restore)
  },
  { flush: 'sync' },
)
function openHidden() {
  router.push('/item/' + ui.hidden.id)
  ui.hidden = null
}
function showHidden() {
  ui.hidden = null
  applyView(ui, { sort: ui.sort })
}
function deleteGroup() {
  if (confirm('Delete group “' + ui.topic.name + '”? All media will stay in the library.'))
    ui.run(() => ui.api('/groups/' + ui.group, 'DELETE'))
}
</script>
<template>
  <main v-if="!open" class="login">
    <form v-if="$route.name === 'pair'" @submit.prevent="pair">
      <strong class="brand"><img src="/assets/mark.svg" alt="" />media-recs</strong>
      <h1>Pair this browser</h1>
      <p>Enter the 10-digit code from the desktop terminal within two minutes. It works once.</p>
      <label
        >Pairing code<input
          v-model.trim="code"
          type="password"
          inputmode="numeric"
          pattern="[0-9]{10}"
          maxlength="10"
          autocomplete="off"
          required
          autofocus
          :disabled="pairing"
      /></label>
      <RememberChoice v-model="remember" :disabled="pairing" />
      <p role="alert" v-if="error">{{ error }}</p>
      <button class="primary" :disabled="pairing">Pair browser</button>
      <button type="button" :disabled="pairing" @click="manualSignIn">Use owner key</button>
    </form>
    <form v-else @submit.prevent="signIn">
      <strong class="brand"><img src="/assets/mark.svg" alt="" />media-recs</strong>
      <h1>Open your library</h1>
      <p>
        Enter the owner key shown in your terminal. For a new desktop pairing code, stop media-recs
        with Ctrl+C and reopen the shortcut.
      </p>
      <label
        >Owner key
        <input
          type="password"
          required
          v-model.trim="ownerKey"
          autofocus
          autocomplete="off"
          :disabled="ui.locking || ui.remembering"
        />
      </label>
      <RememberChoice v-model="remember" :disabled="ui.locking || ui.remembering" />
      <p role="alert" v-if="error">{{ error }}</p>
      <button class="primary" :disabled="ui.locking || ui.remembering">Open library</button>
    </form>
  </main>
  <div v-else class="shell" :class="{ expanded: navigation && !ui.detail }">
    <header :inert="writing">
      <button
        class="icon"
        v-if="!ui.detail"
        aria-label="Toggle navigation"
        aria-controls="navigation"
        :aria-expanded="navigation"
        @click="navigation = !navigation"
      >
        <Menu />
      </button>
      <strong class="brand"><img src="/assets/mark.svg" alt="" />media-recs</strong>
      <label v-if="!ui.detail" class="search"
        ><Search /><input
          ref="searchBox"
          type="search"
          placeholder="Search titles, creators and tags"
          title="Search (press /)"
          aria-keyshortcuts="/"
          aria-label="Search"
          v-model="query"
      /></label>
      <button class="icon" aria-label="Refresh" title="Refresh" @click="ui.refresh()">
        <RefreshCw />
      </button>
      <button class="primary" @click="ui.show('links')"><Plus />Add media</button>
      <button class="icon" aria-label="Lock library" title="Lock library" @click="ui.lock">
        <Lock />
      </button>
    </header>
    <LibraryNav v-show="navigation && !ui.detail" :inert="writing" @navigate="navigate" />
    <main tabindex="-1" :inert="writing" :class="{ selecting: ui.checked.length }">
      <template v-if="!ui.detail"
        ><div class="heading">
          <h1>
            <span v-if="ui.filters.favorite">Favorites / </span
            ><span v-if="ui.filters.continue_view">Continue / </span>{{ pageName
            }}<span v-if="ui.filters.media_type && filter !== 'all'"> / {{ tabName }}</span
            ><span v-if="ui.topicLabel"> / {{ ui.topicLabel }}</span>
          </h1>
          <button
            class="filters"
            :aria-pressed="panel === 'Filters'"
            @click="panel = panel === 'Filters' ? '' : 'Filters'"
          >
            <SlidersHorizontal />Filters <b v-if="filterCount">{{ filterCount }}</b>
          </button>
          <div class="view" role="group" aria-label="Layout">
            <button
              class="icon"
              aria-label="Grid view"
              title="Grid view"
              :aria-pressed="view === 'grid'"
              @click="view = 'grid'"
            >
              <LayoutGrid />
            </button>
            <button
              class="icon"
              aria-label="List view"
              title="List view"
              :aria-pressed="view === 'list'"
              @click="view = 'list'"
            >
              <List />
            </button>
            <ViewMenu />
          </div>
        </div>
        <MediaPages />
        <ContinuePage v-if="ui.filters.continue_view" />
        <div v-if="hasSourceFilters" class="actions">
          <p>Broadcast or transcript filters are active across media pages.</p>
          <button @click="reviewSourceFilters">Review source filters</button>
          <button @click="clearSourceFilters">Clear source filters</button>
        </div>
        <div v-if="ui.filters.blocked" class="actions">
          <strong>Blocked videos</strong>
          <button @click="delete ui.filters.blocked">Back to library</button>
          <button @click="panel = 'Preferences'">Manage blocks</button>
        </div>
        <div v-if="ui.filters.later || ui.filters.creator || ui.filters.health" class="actions">
          <strong>{{
            ui.filters.later
              ? 'Save for later · Drag a card before another to reorder'
              : ui.filters.creator || ui.filters.health
          }}</strong>
          <button @click="clearView">Clear view</button>
        </div>
        <div v-if="ui.filters.session_id" class="actions">
          <strong>Session #{{ ui.filters.session_id }}</strong>
          <button @click="delete ui.filters.session_id">Clear session filter</button>
        </div>
        <div v-if="topic" class="actions">
          <button @click="ui.show('rename', topic)">Rename group</button>
          <button class="danger" @click="deleteGroup">Delete group</button>
        </div>
        <div class="actions" v-if="!panel && info.taste?.revision === 0 && info.stats.rated < 3">
          <button @click="panel = 'Taste'">Set up your taste profile</button>
          <p>Help your assistant choose topics, formats and length.</p>
        </div>
        <div v-if="panel" class="panel settings">
          <button class="icon close" aria-label="Close panel" @click="panel = ''"><X /></button>
          <component ref="activePanel" :is="panels[panel]" />
        </div>
      </template>
      <p v-if="error" role="alert">{{ error }}</p>
      <div v-if="notice || ui.hidden || ui.recycleUndo || ui.changeUndo" class="notice-stack">
        <p v-if="notice" role="status" class="notice">
          {{ notice
          }}<button class="icon" aria-label="Dismiss notice" @click="notice = ''"><X /></button>
        </p>
        <div v-if="ui.hidden" class="notice" role="status">
          {{
            ui.hidden.count === 1
              ? 'The new item is hidden by the current view.'
              : ui.hidden.count + ' new items are hidden by the current view.'
          }}
          <button @click="openHidden">
            {{ ui.hidden.count === 1 ? 'Open item' : 'Open first item' }}
          </button>
          <button @click="showHidden">Clear filters</button>
          <button class="icon" aria-label="Dismiss hidden item notice" @click="ui.hidden = null">
            <X />
          </button>
        </div>
        <div v-if="ui.changeUndo" class="notice" role="status">
          <span class="message">{{ ui.changeUndo.message }}</span>
          <button
            :aria-label="'Undo ' + ui.changeUndo.label"
            @click="ui.changeRecycle(ui.changeUndo.id, 'POST')"
          >
            Undo
          </button>
          <button class="icon" aria-label="Dismiss change notice" @click="ui.changeUndo = null">
            <X />
          </button>
        </div>
        <div v-if="ui.recycleUndo" class="notice" role="status">
          {{ ui.recycleUndo.count }} {{ ui.recycleUndo.count === 1 ? 'item' : 'items' }} moved to
          the recycle bin
          <button
            aria-label="Undo move to recycle bin"
            @click="ui.changeRecycle(ui.recycleUndo.id, 'POST')"
          >
            Undo
          </button>
          <button class="icon" aria-label="Dismiss recycle notice" @click="ui.recycleUndo = null">
            <X />
          </button>
        </div>
      </div>
      <BulkControls v-if="!ui.detail" />
      <RouterView v-if="ui.detail || ui.pageReady" :key="$route.path" />
      <p v-else-if="ui.loadingPage" role="status">Loading links…</p>
      <LibraryPager v-if="!ui.detail && info.stats.total && ui.browsing === 'pages'" />
    </main>
    <EditorDialog ref="editor" />
  </div>
</template>
