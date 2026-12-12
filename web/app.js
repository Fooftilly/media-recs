const ratings = [
  { id: 'like', name: 'Liked', label: 'Like' },
  { id: 'neutral', name: 'Neutral', label: 'Neutral' },
  { id: 'dislike', name: 'Disliked', label: 'Dislike' },
]

const thumbnail = {
  mounted(el, {value}) {
    const controller = new AbortController()
    const observer = new IntersectionObserver(async entries => {
      if (!entries.some(entry => entry.isIntersecting)) return
      observer.disconnect()
      try {
        const response = await fetch('/items/' + value.id + '/thumbnail', {
          headers: {Authorization: 'Bearer ' + value.owner},
          signal: controller.signal,
        })
        if (response.status !== 200) { el.hidden = true; return }
        const blob = await response.blob()
        if (!controller.signal.aborted) el.src = URL.createObjectURL(blob)
      } catch {
        el.hidden = true
      }
    })
    observer.observe(el)
    el.releaseThumbnail = () => {
      observer.disconnect()
      controller.abort()
      if (el.src) URL.revokeObjectURL(el.src)
    }
  },
  unmounted(el) { el.releaseThumbnail() },
}

Vue.createApp({
  directives: {thumbnail},
  data: () => ({
    info: {}, settings: null, health: {}, panel: '', checked: [], filters: {},
    options: {kind:['video','page'], status:['pending','watched','dismissed'], source:['owner','agent'],
              metadata_status:['queued','ready','failed','unavailable']},
    page: 1, size: 25, sort: 'Newest', bulkValue: '', operation: 'rate',
    agentName: '', token: '', oldTag:'', newTag:'', playlist:'', importMode:'merge',
    rule: {kind:'topic',preference:'exclude',value:''},
    correctionFields: ['title','channel','channel_id','author','description','published','language','duration_seconds'],
    fixes:{}, language:'en', transcript:'',
    generation: 0, writing: false, timer: null, pollFailures: 0, pollError: '',
    key: sessionStorage.getItem('owner') || '', open: false, saving: false,
    items: [], groups: [], query: '', filter: 'all', group: null, editing: null,
    selected: null, comment: '', tagText: '',
    mode: '', name: '', raw: '', title: '', rating: 'like', target: null,
    error: '', notice: '', ratings,
    tabs: [{ id: 'all', name: 'All links' }, { id: 'pending', name: 'Unrated' }, ...ratings],
  }),
  mounted() {
    if (this.key) this.refresh()
  },
  beforeUnmount() { this.stopPolling() },
  watch: {
    filters: {deep:true, handler() { this.page = 1 }},
    query() { this.page=1 }, filter() { this.page=1 }, group() { this.page=1 },
    panel() { this.token='' },
  },
  computed: {
    allTags() { return [...new Set(this.items.flatMap(i=>i.tags))].sort() },
    pages() { return Math.max(1, Math.ceil(this.shown.length / this.size)) },
    current() { return Math.min(this.page, this.pages) },
    pageItems() { return this.shown.slice((this.current-1)*this.size,this.current*this.size) },
    topic() { return this.groups.find(g => g.id === this.group) },
    tags() { return this.tagText.split(',').map(tag => tag.trim()).filter(Boolean) },
    urls() { return this.raw.split(/\r?\n/).map(s => s.trim()).filter(Boolean) },
    scoped() { return this.items.filter(i => !this.group || i.groups.includes(this.group)) },
    counts() {
      const counts = { all: this.scoped.length, pending: 0, like: 0, neutral: 0, dislike: 0 }
      for (const i of this.scoped) counts[i.rating || 'pending']++
      return counts
    },
    shown() {
      const term = this.query.toLowerCase().trim()
      const f = this.filters
      const result = this.scoped.filter(i =>
        Object.keys(this.options).every(k => !f[k] || i[k] === f[k]) &&
        (!f.channel || (i.metadata.channel || '').toLowerCase().includes(f.channel.toLowerCase())) &&
        (!f.tag || i.tags.some(t=>t.toLowerCase()===f.tag.toLowerCase())) &&
        (!f.since || i.created.slice(0,10)>=f.since) && (!f.until || i.created.slice(0,10)<=f.until) &&
        (this.filter === 'all' || (i.rating || 'pending') === this.filter) &&
        [i.title, i.reason, i.url, i.user_comment, ...i.tags, i.metadata.title, i.metadata.channel,
          i.metadata.author, i.metadata.description, ...(i.metadata.tags || [])].some(s => s?.toLowerCase().includes(term)))
      if (this.sort === 'Oldest' || this.sort === 'Newest') {
        const direction = this.sort === 'Oldest' ? 1 : -1
        return result.sort((a, b) => direction * (a.created.localeCompare(b.created) || a.id - b.id))
      }
      const key = i => this.sort==='Title' ? i.title || i.metadata.title || i.url :
        this.sort==='Channel' ? i.metadata.channel || '' : i.metadata.published || ''
      return result.sort((a,b) => key(a).localeCompare(key(b)) * (this.sort==='Published' ? -1 : 1))
    },
  },
  methods: {
    saveSettings() {
      const changes = {}
      for (const field of ['automatic', 'days', 'retry_hours']) {
        if (this.settings[field] !== this.info.settings[field]) changes[field] = this.settings[field]
      }
      return this.run(async () => {
        if (Object.keys(changes).length) {
          await this.api('/settings', 'PATCH', changes)
          Object.assign(this.info.settings, changes)
        }
        this.notice = 'Settings saved'
      })
    },
    change(path, method, body) {
      return this.run(async () => {
        await this.api(path, method, body)
        this.notice = 'Changes saved'
      })
    },
    togglePage(on) {
      const ids = new Set(this.checked)
      for (const row of this.pageItems) on ? ids.add(row.id) : ids.delete(row.id)
      this.checked = [...ids]
    },
    bulk() {
      const action = this.operation
      if (action === 'delete' && !confirm('Permanently delete all ' + this.checked.length + ' selected links, including selections on other pages?')) return
      const body = { ids: this.checked, action, value: String(this.bulkValue) }
      if (action === 'tag') body.tags = this.bulkValue.split(',').map(t => t.trim()).filter(Boolean)
      if (action === 'group') body.group_id = Number(this.bulkValue)
      this.run(async () => {
        await this.api('/bulk', 'POST', body)
        this.checked = []
        this.notice = 'Selection updated'
      })
    },
    setStatus(item, event) {
      const value = event.target.value
      event.target.value = item.status
      return this.change('/bulk', 'POST', { ids: [item.id], action: 'status', value })
    },
    saveRule() {
      this.run(async () => {
        await this.api('/rules', 'POST', this.rule)
        this.rule.value = ''
      })
    },
    mergeTags() {
      if (confirm('Rename or merge this tag across the entire library?'))
        this.change('/tags/merge', 'POST', { old: this.oldTag, new: this.newTag })
    },
    diagnose() {
      this.run(async () => { this.health = await this.api('/health') })
    },
    issue() {
      this.run(async () => {
        const data = await this.api('/agents', 'POST', { name: this.agentName })
        this.token = data.token
        this.agentName = ''
      })
    },
    revoke(agent) {
      if (!confirm('Revoke access for ' + agent.name + '?')) return
      this.token = ''
      this.change('/agents/' + agent.id, 'DELETE')
    },
    async download(fmt) {
      try {
        const result = await fetch('/export/' + fmt, { headers: { Authorization: 'Bearer ' + this.key } })
        if (!result.ok) throw Error('Export failed. Refresh and try again.')
        const a = document.createElement('a')
        a.href = URL.createObjectURL(await result.blob())
        a.download = 'yt-recs-' + new Date().toISOString().slice(0,10) + '.' + fmt
        a.click()
        setTimeout(() => URL.revokeObjectURL(a.href), 30000)
      } catch (error) { this.error = error.message }
    },
    importFile() {
      const file = this.$refs.upload.files[0]
      const mode = this.importMode
      if (!file || (mode === 'restore' && !confirm('Replace ALL links, groups and rules? Manual lookups in the archive will resume even if automatic requests are paused. Export your current library first.'))) return
      this.run(async () => {
        const result = await this.api('/import', 'POST', {
          mode, format: file.name.toLowerCase().endsWith('.csv') ? 'csv' : 'json', text: await file.text(),
        })
        this.notice = result.added + ' added · ' + result.existing + ' existing'
        this.importMode = 'merge'
        this.checked = []
        this.group = null
        this.$refs.upload.value = ''
      })
    },
    importPlaylist() {
      this.run(async () => {
        this.notice = 'Reading playlist…'
        const result = await this.api('/playlist','POST',{url:this.playlist, group_id:this.group})
        this.notice = result.filter(i=>i.inserted).length + ' added from playlist'
        this.playlist = ''
      })
    },
    readTranscript(item) {
      this.run(async () => {
        this.transcript = (await this.api('/items/' + item.id + '/transcript')).text
        this.show('transcript',item)
      })
    },

    stopPolling() {
      this.generation++
      this.open = false
      clearTimeout(this.timer)
    },
    lock() {
      this.stopPolling()
      sessionStorage.removeItem('owner')
      location.reload()
    },
    async api(path, method = 'GET', body) {
      const response = await fetch(path, {
        method, body: JSON.stringify(body),
        headers: { Authorization: 'Bearer ' + this.key, 'Content-Type': 'application/json' },
      })
      const data = await response.json()
      if (!response.ok) {
        const error = Error(typeof data.detail === 'string' ? data.detail : 'Check your input.')
        error.status = response.status
        throw error
      }
      return data
    },
    async load(version) {
      const data = await this.api('/library')
      if (version !== this.generation) return
      if (data.settings) {
        data.settings.automatic = Boolean(data.settings.automatic)
        const previous = this.info.settings
        if (!this.settings) this.settings = {}
        for (const field of ['automatic', 'days', 'retry_hours']) {
          if (!previous || this.settings[field] === previous[field]) {
            this.settings[field] = data.settings[field]
          }
        }
      }
      this.info = data
      const ids = new Set(data.items.map(i=>i.id))
      this.checked = (this.checked || []).filter(id=>ids.has(id))
      this.groups = data.groups
      this.items = data.items
      if (!this.topic) this.group = null
      sessionStorage.setItem('owner', this.key)
      this.open = true
    },
    schedulePoll(version) {
      const {active, due, settings, manual} = this.info
      if (!this.open || !(active || (due && settings?.automatic) || manual)) return
      const delay = Math.min(60000, 5000 * 2 ** this.pollFailures)
      this.timer = setTimeout(() => {
        if (version === this.generation && this.open) return this.run(null, true)
      }, delay)
    },
    async run(action, quiet = false) {
      if (this.writing) { this.error = "Wait for the current save to finish."; return }
      clearTimeout(this.timer)
      const version = ++this.generation
      this.writing = Boolean(action)
      if (!quiet) this.error = this.notice = this.pollError = ''
      try {
        if (action) await action()
        await this.load(version)
        if (version !== this.generation) return
        this.pollFailures = 0
        if (this.error === this.pollError) this.error = ''
        this.pollError = ''
      } catch (error) {
        if (version !== this.generation) return
        if (error.status === 401) {
          this.token = ''
          sessionStorage.removeItem('owner')
          this.open = false
        }
        if (quiet && this.open) {
          this.pollFailures = Math.min(4, this.pollFailures + 1)
          if (!this.error || this.error === this.pollError) this.error = this.pollError = error.message
        } else {
          this.error = error.message
        }
      } finally {
        if (version === this.generation) {
          this.writing = false
          this.schedulePoll(version)
        }
      }
    },
    refresh() { return this.run(null) },
    refreshMetadata(item) {
      this.run(() => this.api('/items/' + item.id + '/refresh', 'POST'))
    },
    details(item) {
      const m = item.metadata
      return [
        m.channel || m.author, m.published,
        m.duration_seconds != null ? Math.ceil(m.duration_seconds / 60) + ' min' : '',
        m.language, m.view_count != null ? m.view_count.toLocaleString() + ' views' : '',
      ].filter(Boolean).join(' · ')
    },
    removeTag(item, tag) {
      if (confirm('Remove “' + tag + '” from this link?'))
        this.run(() => this.api('/items/' + item.id + '/tags?tag=' + encodeURIComponent(tag), 'DELETE'))
    },
    show(mode, item = null) {
      if (this.saving) return
      this.selected = item
      this.comment = item?.user_comment || ''
      this.tagText = ''
      this.mode = mode
      this.name = this.raw = this.title = this.error = ''
      if (mode === 'edit') {
        this.title = item.title
        this.fixes = { ...item.corrections }
      }
      if (mode === 'rename') this.name = item.name
      this.rating = 'like'
      this.target = this.group
      this.$nextTick(() => this.$refs.dialog.showModal())
    },
    async submit() {
      if (this.saving || this.writing) { this.error = 'Save already in progress.'; return }
      this.saving = true
      await this.run(async () => {
        if (this.mode === 'edit') {
          const corrections = Object.fromEntries(Object.entries(this.fixes).filter(([,v])=>v!=='' && v!=null))
          await this.api('/items/'+this.selected.id+'/details','PUT',{title:this.title,corrections})
        } else if (this.mode === 'transcript') {
          await this.api('/items/'+this.selected.id+'/transcript?language='+encodeURIComponent(this.language),'POST')
          this.notice = 'Transcript saved. Open Transcript to read it.'
        } else if (this.mode === 'rename') {
          await this.api('/groups/'+this.selected.id,'PUT',{name:this.name})
        } else if (this.mode === 'links') {
          const result = await this.api('/items', 'POST', {
            urls: this.urls, title: this.title, tags: this.tags, rating: this.rating, group_id: this.target,
          })
          const added = result.filter(r => r.inserted).length
          this.notice = added + ' added · ' + (result.length - added) + ' already saved'
          this.group = this.target
          this.filter = 'all'
          this.query = ''
        } else if (this.mode === 'comment') {
          await this.api('/items/' + this.selected.id + '/comment', 'PUT', { user_comment: this.comment })
          this.notice = this.comment.trim() ? 'Comment saved' : 'Comment removed'
        } else if (this.mode === 'tags') {
          await this.api('/items/' + this.selected.id + '/tags', 'POST', { tags: this.tags })
          this.notice = 'Tags saved'
        } else {
          const group = await this.api('/groups', 'POST', { name: this.name })
          this.notice = 'Group ready · ' + group.name
        }
        this.$refs.dialog.close()
      })
      this.saving = false
    },
    rate(item, id) {
      this.run(() => this.api('/items/' + item.id, 'PATCH', { rating: item.rating === id ? null : id }))
    },
    editGroups(item) { this.editing = this.editing === item.id ? null : item.id },
    membership(item, group, event) {
      const checked = event.target.checked
      event.target.checked = !checked
      this.run(() => this.api('/groups/' + group.id + '/' + item.id, checked ? 'POST' : 'DELETE'))
    },
    remove(item) {
      if (confirm('Delete this link, rating, comment and tags?\n' + item.url))
        this.run(() => this.api('/items/' + item.id, 'DELETE'))
    },
    deleteGroup() {
      if (confirm('Delete group “' + this.topic.name + '”? All links will stay in the library.'))
        this.run(() => this.api('/groups/' + this.group, 'DELETE'))
    },
  },
}).mount('#app')
