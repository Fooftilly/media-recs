// The browser creates this document only for a toolbar action. No page scripts.
const api = globalThis.browser ?? globalThis.chrome
const get = (id) => document.getElementById(id)
const note = (text) => {
  get('message').textContent = text
}
const types = {
  article: 'Article',
  book: 'Book',
  paper: 'Paper',
  film: 'Film',
  tv_show: 'TV show',
  music: 'Music',
  course: 'Course',
  podcast: 'Podcast',
  video: 'Video',
  documentary: 'Documentary',
  online_text: 'Online text',
  web: 'Web page',
  other: 'Other',
}
const statuses = {
  pending: 'Pending',
  in_progress: 'In progress',
  watched: 'Completed',
  dismissed: 'Dismissed',
}

function matches(host, domains) {
  return domains.some((domain) => host === domain || host.endsWith('.' + domain))
}

function detect(host, path, title) {
  if (
    matches(host, [
      'doi.org',
      'arxiv.org',
      'pubmed.ncbi.nlm.nih.gov',
      'semanticscholar.org',
      'biorxiv.org',
    ])
  )
    return 'paper'
  if (matches(host, ['openlibrary.org', 'books.google.com', 'goodreads.com', 'gutenberg.org']))
    return 'book'
  if (matches(host, ['themoviedb.org', 'imdb.com'])) {
    return path.startsWith('/tv/') || /\bTV (?:series|show|mini series)\b/i.test(title)
      ? 'tv_show'
      : 'film'
  }
  if (matches(host, ['podcasts.apple.com']) || /^\/(episode|show)\//.test(path)) return 'podcast'
  if (
    matches(host, [
      'spotify.com',
      'bandcamp.com',
      'music.apple.com',
      'soundcloud.com',
      'musicbrainz.org',
    ])
  )
    return 'music'
  if (
    matches(host, ['coursera.org', 'udemy.com', 'edx.org', 'ocw.mit.edu', 'khanacademy.org']) ||
    /\/courses?\//.test(path)
  )
    return 'course'
  return 'article'
}

function choices(id, options, selected, onChange) {
  const group = get(id)
  function choose(value) {
    group.dataset.value = value
    for (const child of group.children) child.setAttribute('aria-pressed', child.value === value)
  }
  for (const [value, text] of Object.entries(options)) {
    const button = document.createElement('button')
    button.type = 'button'
    button.value = value
    button.textContent = text
    button.onclick = () => {
      if (group.dataset.value !== value) {
        choose(value)
        onChange?.()
      }
    }
    group.append(button)
  }
  choose(selected)
}

let url, token, endpoint
let reviewed = null
let busy = false

function reset() {
  reviewed = null
  get('links').replaceChildren()
  get('submit').textContent = 'Check page'
  get('submit').hidden = false
  note('Check for matches before saving.')
}
function pair() {
  token = null
  reviewed = null
  get('key').value = ''
  get('pair').hidden = false
  get('capture').hidden = get('submit').hidden = get('forget').hidden = true
  get('links').replaceChildren()
  note('Use a separate capture key for each browser.')
}

function show(result) {
  get('links').replaceChildren()
  get('options').hidden = true
  get('submit').hidden = true
  if (result.result === 'existing' || result.result === 'saved') {
    note(
      result.result === 'saved'
        ? 'Saved unrated.'
        : 'Already saved. The original details and feedback are unchanged.',
    )
  } else {
    reviewed = result.matches || []
    const possible = reviewed.length > 0
    note(
      possible
        ? 'Similar title. Review the saved item before adding a separate work.'
        : 'No match found. New items are unrated.',
    )
    get('options').hidden = false
    get('submit').textContent = possible ? 'Save as a separate work' : 'Save unrated'
    get('submit').hidden = false
  }
  for (const id of result.matches || (result.id ? [result.id] : [])) {
    const link = document.createElement('a')
    link.href = endpoint + '/#/item/' + id
    link.target = '_blank'
    link.rel = 'noopener noreferrer'
    link.textContent = 'Open item #' + id
    get('links').append(link)
  }
}
function appUrl(key) {
  const parts = /^media-capture\.([1-9][0-9]{0,4})\.[A-Za-z0-9_-]{43}$/.exec(key)
  if (!parts || +parts[1] > 65535 || +parts[1] === 8791)
    throw Error('Paste a capture key from Library tools.')
  return 'http://127.0.0.1:' + parts[1]
}
async function request(action, connecting = false) {
  if (busy) return
  busy = true
  const controls = [
    get('submit'),
    get('forget'),
    get('pair').querySelector('button'),
    document.querySelector('fieldset'),
  ]
  controls.forEach((c) => (c.disabled = true))
  note(action === 'save' ? 'Saving…' : 'Checking the library…')
  try {
    endpoint = appUrl(token)
    const body = {
      action,
      url,
      title: get('title').value.trim(),
      media_type: get('types').dataset.value,
    }
    if (action === 'save') {
      body.status = get('statuses').dataset.value
      body.tags = get('tags')
        .value.split(',')
        .map((t) => t.trim())
        .filter(Boolean)
      body.separate_from = reviewed
    }
    let response
    try {
      response = await fetch(endpoint + '/capture/page', {
        method: 'POST',
        redirect: 'error',
        credentials: 'omit',
        referrerPolicy: 'no-referrer',
        signal: AbortSignal.timeout(8000),
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
        body: JSON.stringify(body),
      })
    } catch {
      throw Error(
        'No reply. Check that media-recs is running and loopback access is allowed. Retry safely. Nothing was queued.',
      )
    }
    if (response.status === 401) {
      await api.storage.local.remove('captureKey')
      pair()
      throw Error('Key revoked or rejected. Pair with a current capture key.')
    }
    if (!response.ok) {
      const detail = (await response.json().catch(() => ({}))).detail
      throw Error(
        typeof detail === 'string'
          ? detail
          : 'Check the title, URL and tags. Use up to 25 tags of 60 characters each.',
      )
    }
    const result = await response.json()
    if (connecting) {
      if (get('remember').checked) await api.storage.local.set({ captureKey: token })
      else await api.storage.local.remove('captureKey')
      get('key').value = ''
      get('pair').hidden = true
    }
    get('capture').hidden = get('forget').hidden = false
    show(result)
  } catch (error) {
    note(error.message)
  } finally {
    controls.forEach((c) => (c.disabled = false))
    busy = false
  }
}

async function start() {
  if (!api?.tabs || !api?.storage)
    throw Error('Install the extension from Library tools and use its toolbar button.')
  const [tab] = await api.tabs.query({ active: true, currentWindow: true })
  if (!tab?.url || !/^https?:\/\//i.test(tab.url))
    throw Error('Open a regular HTTP or HTTPS page, or use Add media in the app.')
  const page = new URL(tab.url)
  const host = page.hostname.replace(/\.+$/, '')
  if (matches(host, ['youtube.com', 'youtu.be', 'youtube-nocookie.com']))
    throw Error('Use the YouTube companion on this site.')
  if (page.username || page.password || page.href.length > 2083)
    throw Error('Use Add media with a shorter public link without credentials.')
  url = page.href
  get('url').textContent = url
  get('title').value = (tab.title?.trim() || host).slice(0, 250)
  choices('types', types, detect(host, page.pathname, tab.title), reset)
  choices('statuses', statuses, 'pending')
  get('title').oninput = reset
  get('pair').onsubmit = (event) => {
    event.preventDefault()
    token = get('key').value.trim()
    request('preview', true)
  }
  get('capture').onsubmit = (event) => {
    event.preventDefault()
    request(reviewed ? 'save' : 'preview')
  }
  get('forget').onclick = async () => {
    await api.storage.local.remove('captureKey')
    pair()
  }
  token = (await api.storage.local.get('captureKey')).captureKey
  if (!token) {
    pair()
    return
  }
  get('pair').hidden = true
  get('capture').hidden = get('forget').hidden = false
  reset()
  await request('preview')
}
start().catch((error) => note(error.message))
