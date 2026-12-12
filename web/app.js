const ratings = [
  { id: 'like', name: 'Liked', label: 'Like' },
  { id: 'neutral', name: 'Neutral', label: 'Neutral' },
  { id: 'dislike', name: 'Disliked', label: 'Dislike' },
]

Vue.createApp({
  data: () => ({
    generation: 0, writing: false, timer: null,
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
  beforeUnmount() { clearTimeout(this.timer) },
  computed: {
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
      return this.scoped.filter(i =>
        (this.filter === 'all' || (i.rating || 'pending') === this.filter) &&
        [i.title, i.reason, i.url, i.user_comment, ...i.tags, i.metadata.title, i.metadata.channel,
          i.metadata.author, ...(i.metadata.tags || [])].some(s => s?.toLowerCase().includes(term)))
    },
  },
  methods: {
    lock() {
      this.generation++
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
      this.groups = data.groups
      this.items = data.items
      if (!this.topic) this.group = null
      sessionStorage.setItem('owner', this.key)
      this.open = true
      if (this.items.some(i => i.metadata_status === 'queued')) {
        this.timer = setTimeout(() => {
          this.run(null, true)
        }, 5000)
      }
    },
    async run(action, quiet = false) {
      if (this.writing) return
      clearTimeout(this.timer)
      const version = ++this.generation
      this.writing = Boolean(action)
      if (!quiet) this.error = this.notice = ''
      try {
        if (action) await action()
        await this.load(version)
      } catch (error) {
        if (version !== this.generation) return
        if (error.status === 401) {
          sessionStorage.removeItem('owner')
          this.open = false
        }
        this.error = error.message
      } finally {
        if (version === this.generation) this.writing = false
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
      this.selected = item
      this.comment = item?.user_comment || ''
      this.tagText = ''
      this.mode = mode
      this.name = this.raw = this.title = this.error = ''
      this.rating = 'like'
      this.target = this.group
      this.$nextTick(() => this.$refs.dialog.showModal())
    },
    async submit() {
      this.saving = true
      await this.run(async () => {
        if (this.mode === 'links') {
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
