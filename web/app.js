const ratings = [
  { id: 'like', name: 'Liked', label: 'Like' },
  { id: 'neutral', name: 'Neutral', label: 'Neutral' },
  { id: 'dislike', name: 'Disliked', label: 'Dislike' },
]

Vue.createApp({
  data: () => ({
    key: sessionStorage.getItem('owner') || '', open: false, saving: false,
    items: [], groups: [], query: '', filter: 'all', group: null, editing: null,
    mode: '', name: '', raw: '', title: '', rating: 'like', target: null,
    error: '', notice: '', ratings,
    tabs: [{ id: 'all', name: 'All links' }, { id: 'pending', name: 'Unrated' }, ...ratings],
  }),
  mounted() {
    if (this.key) this.refresh()
  },
  computed: {
    topic() { return this.groups.find(g => g.id === this.group) },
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
        [i.title, i.reason, i.url].some(s => s.toLowerCase().includes(term)))
    },
  },
  methods: {
    lock() {
      sessionStorage.removeItem('owner')
      location.reload()
    },
    async api(path, method = 'GET', body) {
      const response = await fetch(path, {
        method, body: JSON.stringify(body),
        headers: { Authorization: 'Bearer ' + this.key, 'Content-Type': 'application/json' },
      })
      const data = await response.json()
      if (response.status === 401) {
        sessionStorage.removeItem('owner')
        this.open = false
      }
      if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Check your input.')
      return data
    },
    async load() {
      const data = await this.api('/library')
      this.groups = data.groups
      this.items = data.items
      if (!this.topic) this.group = null
      sessionStorage.setItem('owner', this.key)
      this.open = true
    },
    async run(action) {
      this.error = this.notice = ''
      try { await action(); await this.load() }
      catch (error) { this.error = error.message }
    },
    refresh() { return this.run(() => {}) },
    show(mode) {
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
            urls: this.urls, title: this.title, rating: this.rating, group_id: this.target,
          })
          const added = result.filter(r => r.inserted).length
          this.notice = added + ' added · ' + (result.length - added) + ' already saved'
          this.group = this.target
          this.filter = 'all'
          this.query = ''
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
      if (confirm('Delete this link and its rating?\n' + item.url))
        this.run(() => this.api('/items/' + item.id, 'DELETE'))
    },
    deleteGroup() {
      if (confirm('Delete group “' + this.topic.name + '”? All links will stay in the library.'))
        this.run(() => this.api('/groups/' + this.group, 'DELETE'))
    },
  },
}).mount('#app')
