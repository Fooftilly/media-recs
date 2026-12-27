// ==UserScript==
// @name         media-recs · Save from YouTube
// @namespace    https://github.com/Fooftilly/media-recs
// @version      2.5.1
// @description  Save, rate and organize YouTube videos in your local media-recs library.
// @match        https://www.youtube.com/*
// @match        https://youtube.com/*
// @match        https://m.youtube.com/*
// @match        https://music.youtube.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_listValues
// @grant        GM_deleteValue
// @grant        GM_registerMenuCommand
// @connect      127.0.0.1
// @noframes
// @run-at       document-idle
// ==/UserScript==

/* global GM_listValues, GM_deleteValue, GM_xmlhttpRequest, GM_getValue, GM_setValue, GM_registerMenuCommand */

// Adapted from YouTube Recs Companion 1.7.2 for the media-recs owner app.
;(() => {
  'use strict'
  if (window.top !== window.self) return

  function currentVideoId(url = new URL(location.href)) {
    if (/^\/watch\/?$/.test(url.pathname)) {
      const ids = url.searchParams.getAll('v')
      return ids.length === 1 && /^[A-Za-z0-9_-]{11}$/.test(ids[0]) ? ids[0] : null
    }
    return url.pathname.match(/^\/(?:shorts|live|embed|v)\/([A-Za-z0-9_-]{11})\/?$/)?.[1] || null
  }

  function titleFor(id) {
    // During in-page navigation the old title can outlive the old URL.
    const heading = document.querySelector(
      `ytd-watch-flexy[video-id="${id}"] ytd-watch-metadata h1`,
    )
    const meta =
      document.querySelector('meta[itemprop="videoId"]')?.content === id
        ? document.querySelector('meta[name="title"]')?.content
        : ''
    const title = heading?.textContent || meta || ''
    return Array.from(title.trim().replace(/\s+/g, ' ')).slice(0, 250).join('')
  }

  function portOf(key) {
    const match = /^yt-recs\.([1-9]\d{0,4})\.[A-Za-z0-9_-]{43}$/.exec(key)
    return match && Number(match[1]) <= 65535 ? match[1] : null
  }

  function connect() {
    const key = window
      .prompt(
        'Paste the browser key from media-recs → Library tools → YouTube companion. Never paste your owner key.',
      )
      ?.trim()
    if (!key) return
    if (!portOf(key)) {
      window.alert('Invalid browser key. Create one in Library tools.')
      return
    }
    if (pair(key)) return key
  }

  function send(key, route, payload) {
    const timeout = 8000
    let timer, request
    let expired = false
    return new Promise((resolve, reject) => {
      // Some managers ignore the native timeout in fetch mode.
      timer = setTimeout(() => {
        expired = true
        reject()
      }, timeout)
      request = GM_xmlhttpRequest({
        method: 'POST',
        url: 'http://127.0.0.1:' + portOf(key) + '/companion/' + route,
        headers: { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' },
        anonymous: true,
        redirect: 'error',
        timeout,
        data: JSON.stringify(payload),
        onerror: () => reject(),
        onabort: () => reject(),
        ontimeout: () => reject(),
        onload(response) {
          if (response.status !== 200) return reject(response.status)
          try {
            const data = JSON.parse(response.responseText)
            resolve(data)
          } catch {
            reject(502)
          }
        },
      })
    }).finally(() => {
      clearTimeout(timer)
      // Settle first so synchronous abort callbacks and late replies cannot change the result.
      if (expired) request?.abort?.()
    })
  }

  const keyNow = () => GM_getValue('browserKey', '')
  // Keep opt-ins and queue identity in one record per pairing. Even a delayed
  // write to a previous record cannot enable a feature for its replacement.
  const pairingId = () => GM_getValue('pairingId', 'initial')
  const optIns = (id = pairingId()) => GM_getValue('optIns:' + id, {})
  const enabled = (name) => optIns()[name] === true
  const action = (key, id, name, values = {}) =>
    send(key, 'action', { video_id: id, action: name, ...values })
  const options = {
    status: 'Check saved status automatically',
    progress: 'Track playback position',
    watched: 'Mark completed videos watched',
    offline: 'Queue offline saves locally',
  }
  function queued(queueId = optIns().queueId) {
    if (!queueId) return []
    const prefix = 'pending:' + queueId + ':'
    return GM_listValues().filter((k) => k.startsWith(prefix))
  }
  function consentState() {
    const id = pairingId()
    return { key: keyNow(), id, settings: optIns(id) }
  }
  function stillCurrent(before) {
    const now = consentState()
    if (
      before.key === now.key &&
      before.id === now.id &&
      before.settings.revision === now.settings.revision &&
      before.settings.queueId === now.settings.queueId
    )
      return true
    alert(
      'The library or its settings changed in another tab. Review the current settings and try again.',
    )
    return false
  }
  function discard(queueId) {
    if (queueId) for (const k of queued(queueId)) GM_deleteValue(k)
  }
  function pair(key) {
    const before = consentState()
    if (key !== before.key) {
      if (
        queued(before.settings.queueId).length &&
        !confirm('Discard queued saves before changing libraries?')
      )
        return false
      if (!stillCurrent(before)) return false
      const pairing = crypto.randomUUID()
      GM_setValue('pairingId', pairing)
      discard(before.settings.queueId)
      if (before.settings.revision) GM_deleteValue('optIns:' + before.id)
      rated.clear()
      GM_setValue('browserKey', key)
      activeKey = key
      activePairing = pairing
      queueMicrotask(cards)
      // An unpaired panel can finish the action that prompted first setup.
      if (current && !portOf(current.key)) {
        current.key = key
        current.playback = { pairing }
      }
    }
    return true
  }
  function pending(id) {
    return 'pending:' + (optIns().queueId || '') + ':' + id
  }
  // Tracking an unsaved video cannot succeed. Pause its automatic requests, but
  // look again later because another tab or the library can save it too.
  function pauseTracking(session) {
    // A reply can predate a save that finished while it was in flight.
    session.retryAt = session.saved ? 0 : Date.now() + 300000
    session.saved = false
  }
  function resumeTracking(key, id) {
    if (current?.id === id && current.key === key)
      Object.assign(current.playback, { saved: true, retryAt: 0 })
  }
  async function save(key, id, title = titleFor(id)) {
    const data = { video_id: id, title }
    const slot = pending(id)
    try {
      const response = await send(key, 'videos', data)
      if (typeof response?.inserted !== 'boolean') throw 502
      resumeTracking(key, id)
      if (enabled('offline') && key === keyNow()) GM_deleteValue(slot)
      return response.inserted
    } catch (status) {
      if (!status && key === keyNow() && enabled('offline') && slot === pending(id)) {
        const list = queued()
        if (list.length < 100 || list.includes(slot)) {
          GM_setValue(slot, data)
          return null
        }
      }
      throw status
    }
  }
  let retry
  async function flush() {
    const { key, settings } = consentState()
    const { queueId } = settings
    if (!settings.offline || !queueId || !portOf(key)) return
    // A late response can only change the retry state of its original queue.
    if (retry?.queueId !== queueId) retry = { queueId, flushing: false, retryAt: 0, delay: 10000 }
    const state = retry
    if (state.flushing || Date.now() < state.retryAt) return
    const active = () => key === keyNow() && optIns().queueId === queueId && enabled('offline')
    state.flushing = true
    try {
      for (const name of queued(queueId).slice(0, 10)) {
        if (!active()) break
        const data = GM_getValue(name, null)
        if (!data || name !== pending(data.video_id)) continue
        const reply = await send(key, 'videos', data)
        if (!active()) break
        if (typeof reply?.inserted !== 'boolean') throw 502
        resumeTracking(key, data.video_id)
        GM_deleteValue(name)
        if (current?.id === data.video_id) current.button.textContent = '✓ Saved to media-recs'
        state.delay = 10000
      }
    } catch (status) {
      state.retryAt = Date.now() + (status === 401 ? 300000 : state.delay)
      state.delay = Math.min(300000, state.delay * 2)
    } finally {
      state.flushing = false
    }
  }
  function message(added) {
    return added === null ? 'Queued offline' : added ? '✓ Saved to media-recs' : '✓ Already saved'
  }
  function player(id) {
    if (!id || currentVideoId() !== id) return
    const node =
      document.querySelector('ytd-watch-flexy[video-id="' + id + '"] video') ||
      (document.querySelector('meta[itemprop="videoId"]')?.content === id &&
        document.querySelector('video'))
    if (!node || node.closest('.ad-showing, .ad-interrupting')) return
    const actual = node.closest('#movie_player')?.getVideoData?.()?.video_id
    if (!actual || actual === id) return node
  }
  function channelFor(id) {
    const data = player(id)?.closest('#movie_player')?.getVideoData?.()
    if (data?.video_id === id && /^UC[A-Za-z0-9_-]{22}$/.test(data.channel_id))
      return data.channel_id
    if (document.querySelector('meta[itemprop="videoId"]')?.content !== id) return
    const channel = document.querySelector('meta[itemprop="channelId"]')?.content
    if (/^UC[A-Za-z0-9_-]{22}$/.test(channel)) return channel
  }

  const grants = {
    status: 'Check saved and rated status',
    rate: 'Save and rate videos',
    tag_suggestions: 'Search existing tag names',
    watched: 'Mark videos watched',
    details: 'Read rating and comment',
    tag: 'Add tags',
    group: 'Add to existing groups',
    resume: 'Read and write playback position',
    restart: 'Read and write playback position',
    progress: 'Read and write playback position',
    block_channel: 'Block YouTube channels by ID',
  }
  function notice(status, name) {
    if (status === 403 && grants[name])
      return (
        'Permission missing · Enable “' +
        grants[name] +
        '” in Library tools → YouTube companion → Edit permissions.'
      )

    return (
      {
        401: 'Reconnect media-recs',
        403: 'Permission missing · check browser key',
        404: 'Save the video first and check the group name',
        409: 'Position changed · Choose Resume or Restart in menu',
        422: 'Check the supplied value',
      }[status] || 'Check media-recs is running'
    )
  }
  // The userscript manager shares credentials across tabs. Keep per-video
  // progress and status tied to the library that supplied them.
  let activeKey = keyNow()
  let activePairing = pairingId()
  function syncPairing() {
    const key = keyNow()
    const pairing = pairingId()
    if (
      activeKey !== key ||
      activePairing !== pairing ||
      (current && (current.key !== key || current.playback.pairing !== pairing))
    ) {
      activeKey = key
      activePairing = pairing
      rated.clear()
      cards()
      current?.host.remove()
      render()
    }
  }
  async function menu(name) {
    syncPairing()
    const id = currentVideoId(),
      key = keyNow(),
      pairing = pairingId()
    if (!id || !portOf(key)) return alert('Open a video and connect media-recs first.')
    const state = current
    if (!state || state.id !== id) return
    let values = {}
    if (name === 'rate') {
      const rating = prompt('Rating · like, neutral or dislike')?.trim().toLowerCase()
      if (!rating) return
      values = { rating, title: titleFor(id) }
      name = 'save_rate'
    }
    if (name === 'tag') {
      const tags = prompt('Tags separated by commas')
        ?.split(',')
        .map((s) => s.trim())
        .filter(Boolean)
      if (!tags?.length) return
      values = { tags }
    }
    if (name === 'group') {
      const group = prompt('Existing group name')?.trim()
      if (!group) return
      values = { group }
    }
    const manual = name === 'resume' || name === 'restart'
    const session = state.playback
    const active = () =>
      pairing === pairingId() &&
      key === keyNow() &&
      id === currentVideoId() &&
      (manual ? current?.playback === session : current === state)
    if (manual) {
      if (session.manual) return
      session.manual = true
    }
    try {
      if (manual && session.updating) await session.updating
      if (!active()) return
      if (name === 'restart') {
        // A new, deliberate restart may supersede another tab. Bind the
        // confirmation to the revision observed before the user agrees.
        const { item_id, revision } = await action(key, id, 'resume')
        if (!active() || !player(id)) return
        if (!confirm('Clear the saved position and play from the start?')) return
        // Allow cross-tab changes to arrive after the blocking dialog closes.
        await new Promise((resolve) => setTimeout(resolve, 0))
        if (!active() || !player(id)) return
        values = { seconds: 0, item_id, revision }
      }
      const result = await action(key, id, name === 'restart' ? 'progress' : name, values)
      if (!active()) return
      if (name === 'save_rate') {
        if (result?.ok !== true) throw 502
        resumeTracking(key, id)
        hideRated(state, key)
        return
      }
      if (name === 'status') return alert(result.saved ? 'Already saved' : 'Not saved')
      if (name === 'details')
        return alert((result.rating || 'Unrated') + '\n' + (result.comment || 'No comment'))
      if (name === 'resume' || name === 'restart') {
        const video = player(id)
        if (!video) return alert('Player unavailable.')
        if (!Number.isSafeInteger(result.revision) || result.revision < 0) throw 502
        if (name === 'resume' && (!Number.isSafeInteger(result.seconds) || result.seconds < 0))
          throw 502
        session.itemId = result.item_id
        session.revision = result.revision
        if (name === 'restart') video.currentTime = 0
        else if (result.seconds > 0) video.currentTime = result.seconds
        session.resolved = true
        session.pendingResume = false
        session.retryAt = 0
        session.position = name === 'restart' ? 0 : undefined
        current.button.textContent = '✓ Already saved'
        return
      }
      alert('Updated in media-recs')
    } catch (status) {
      if (manual && status === 409 && active()) {
        session.resolved = false
        session.pendingResume = true
      }
      alert(notice(status, name === 'save_rate' ? 'rate' : name))
    } finally {
      if (manual) session.manual = false
    }
  }
  const progressDenied = Symbol('progress denied')
  async function playback(ended = false, eventTarget = null) {
    syncPairing()
    const id = currentVideoId(),
      key = keyNow()
    const progress = enabled('progress')
    const watched = ended && enabled('watched')
    if (!portOf(key) || (!progress && !watched)) return
    const node = player(id)
    const session = current?.playback
    if (
      !node ||
      !session ||
      session.manual ||
      current.id !== id ||
      (eventTarget && eventTarget !== node)
    )
      return
    if (ended && !node.ended) return
    if (!ended && (node.ended || node.currentTime < 1 || !Number.isFinite(node.duration))) return
    const seconds = ended ? 0 : Math.floor(node.currentTime)
    // A validated end belongs to this video even if YouTube advances
    // before an earlier write settles. Capture both opt-ins at the event.
    const previous = session.updating
    if (!ended && (previous || Date.now() < session.retryAt)) return
    // A completed video may outlive navigation, but never its pairing.
    const valid = (name) => session.pairing === pairingId() && key === keyNow() && enabled(name)
    const canSend = (name) =>
      valid(name) && (ended || (current?.playback === session && id === currentVideoId()))
    function warn(status, name) {
      if (status === 404) pauseTracking(session)
      if (current?.playback !== session) return
      if (status === 403) current.permission(name)
      if (status === 409) current.button.textContent = notice(status, name)
    }
    async function resolvePosition() {
      if (session.pendingResume) return false
      if (session.resolved) return true
      const { seconds: saved, revision, item_id } = await action(key, id, 'resume')
      if (!valid('progress')) return false
      // Don't clear an existing position before the owner chooses Resume or Restart.
      if (saved > 0 || (ended && revision !== 0)) {
        session.pendingResume = true
        if (current?.playback === session)
          current.button.textContent = 'Saved · Choose Resume or Restart in menu'
        return false
      }
      if (saved !== 0) return false
      session.itemId = item_id
      session.revision = revision
      session.resolved = true
      return true
    }
    async function write(name, target) {
      if (!canSend(name)) return false
      try {
        const result =
          name === 'watched'
            ? await action(key, id, 'complete', target)
            : await action(key, id, 'progress', { ...target, seconds })
        // An end queued before auto-advance still needs this write's revision.
        if (!valid(name)) return false
        session.itemId = target.item_id
        session.revision = result.revision
        session.position = seconds
        session.resolved = true
        return true
      } catch (status) {
        if (!valid(name)) return false
        if (status === 409) {
          session.resolved = false
          session.pendingResume = true
        }
        warn(status, name)
        // Only an explicit permission denial can fall back to progress alone.
        if (status === 403 && name === 'watched' && progress && session.resolved)
          return write('progress', target)
        return !ended && status === 403 ? progressDenied : false
      }
    }
    const update = (async () => {
      if (previous) {
        // Capture the end's target before waiting. A denied lookup cannot
        // supply an item ID, and a later lookup could find a replacement.
        const fallback =
          watched && canSend('watched') && !session.itemId
            ? action(key, id, 'watch_target').catch(() => null)
            : null
        const outcome = await previous
        if (outcome === progressDenied && watched) {
          const target = session.itemId
            ? { item_id: session.itemId, revision: session.revision }
            : await fallback
          return target ? write('watched', target) : false
        }
        if (outcome !== true || !session.itemId) return false
      }
      if (progress && canSend('progress')) {
        try {
          if (!(await resolvePosition())) return false
        } catch (status) {
          if (!valid('progress')) return false
          warn(status, 'progress')
          if (status !== 403) return false
          if (!watched) return progressDenied
        }
      }
      const target = session.itemId && { item_id: session.itemId, revision: session.revision }
      if (watched && canSend('watched')) {
        try {
          // This grant never reads seconds. Completion resets and marks atomically.
          return write('watched', target || (await action(key, id, 'watch_target')))
        } catch (status) {
          if (valid('watched')) warn(status, 'watched')
          return false
        }
      }
      if (!progress || !target || !session.resolved) return false
      if (!ended && seconds === session.position) return true
      return write('progress', target)
    })()
    session.updating = update
    try {
      await update
    } finally {
      if (session.updating === update) session.updating = null
    }
  }
  function resultId(anchor) {
    if (!anchor) return null
    try {
      const url = new URL(anchor.href)
      if (url.origin === location.origin) return currentVideoId(url)
    } catch {
      return null
    }
  }
  const cardSelector =
    'ytd-video-renderer,ytd-rich-item-renderer,ytd-grid-video-renderer,ytm-video-with-context-renderer,yt-lockup-view-model'
  // Adverts, posts and collections can link to a video that the card is not about.
  const otherCards =
    'ytd-ad-slot-renderer,ad-slot-renderer,ytd-in-feed-ad-layout-renderer,ytd-post-renderer,yt-collection-thumbnail-view-model'
  const feedPage = () => /^\/(feed\/subscriptions\/?)?$/.test(location.pathname)
  const cardStyle = element('style')
  cardStyle.textContent = `
    :where([data-yt-recs-thumbnail]){position:relative}
    .yt-recs-card{
      display:inline-grid;place-items:center;box-sizing:border-box;width:32px;height:32px;
      margin:0;padding:0;border:none;border-radius:50%;cursor:pointer;
      color:white;background:rgba(0,0,0,.65);vertical-align:middle
    }
    [data-yt-recs-thumbnail] > .yt-recs-card{position:absolute;top:4px;left:4px;z-index:3}
    @supports (anchor-scope: --yt-recs-image){
      [data-yt-recs-thumbnail]{anchor-scope:--yt-recs-image}
      [data-yt-recs-image]{anchor-name:--yt-recs-image}
      [data-yt-recs-thumbnail] > .yt-recs-card{
        left:calc(anchor(--yt-recs-image left, 0px) + 4px);
        top:calc(anchor(--yt-recs-image top, 0px) + 4px)
      }
    }
    .yt-recs-card svg{width:22px;height:22px;pointer-events:none}
    .yt-recs-card span{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
    .yt-recs-card:hover,.yt-recs-card:focus-visible{background:rgba(0,0,0,.9)}
    .yt-recs-card:focus-visible{outline:2px solid white;box-shadow:0 0 0 4px black}
    .yt-recs-card:disabled{cursor:progress}
    .yt-recs-card[data-state=saved]{background:#116448}
    .yt-recs-card[data-state=retry]{background:#922b20}
    @media (hover:hover) and (pointer:fine) and (not (any-pointer:coarse)){
      [data-yt-recs-thumbnail] > .yt-recs-card[data-state=save]{opacity:0;pointer-events:none}
      :is(${cardSelector}):is(:hover,:focus-within) .yt-recs-card[data-state=save]{opacity:1;pointer-events:auto}
    }
  `
  document.head.append(cardStyle)

  // Keep the button outside the navigation link. Its parent can span an entire
  // row, so position it against the thumbnail itself, even in RTL layouts.
  const nativeAnchors = CSS.supports('anchor-scope: --yt-recs-image')
  const placements = new WeakMap()
  function clearPlacement(button) {
    const previous = placements.get(button)
    if (!previous) return
    previous.cleanup?.()
    previous.image?.removeAttribute('data-yt-recs-image')
    previous.host.removeAttribute('data-yt-recs-thumbnail')
    button.style.removeProperty('left')
    button.style.removeProperty('top')
    placements.delete(button)
  }
  function placeBookmark(card, button) {
    const image =
      card.querySelector('ytd-thumbnail,yt-thumbnail-view-model,ytm-thumbnail-cover') ||
      card.querySelector(
        'a#thumbnail,a.yt-lockup-view-model__content-image,.media-item-thumbnail-container',
      ) ||
      card.querySelector('a[href*="/watch?"] img,a[href*="/shorts/"] img')
    const host = image?.closest('a')?.parentElement || image || card
    const previous = placements.get(button)
    const unchanged = previous?.image === image && previous.host === host
    if (!unchanged) clearPlacement(button)
    // YouTube replaces class lists on reused nodes. Keep placement independent
    // of those classes and repair missing markers on every card scan.
    if (image) host.toggleAttribute('data-yt-recs-thumbnail', true)
    if (nativeAnchors && image && image !== host) image.toggleAttribute('data-yt-recs-image', true)
    if (button.parentElement !== host) host.append(button)
    if (unchanged) {
      previous.align?.()
      return
    }
    const placement = { image, host }
    placements.set(button, placement)
    if (!image || image === host || nativeAnchors) return
    // Older engines need offsets from the containing block's padding edge.
    placement.align = () => {
      const parent = button.offsetParent
      if (!parent) return
      const origin = parent.getBoundingClientRect()
      const box = image.getBoundingClientRect()
      const left = box.left - origin.left - parent.clientLeft + parent.scrollLeft + 4 + 'px'
      const top = box.top - origin.top - parent.clientTop + parent.scrollTop + 4 + 'px'
      if (button.style.left !== left) button.style.left = left
      if (button.style.top !== top) button.style.top = top
    }
    // A breakpoint can move a fixed-size thumbnail without resizing either box.
    // Only visible fallback bookmarks need layout and viewport listeners.
    const sizes = new ResizeObserver(placement.align)
    const layout = new MutationObserver(placement.align)
    const stop = () => {
      sizes.disconnect()
      layout.disconnect()
      window.removeEventListener('resize', placement.align)
    }
    const visibility = new IntersectionObserver((entries) => {
      if (!entries.at(-1).isIntersecting || placements.get(button) !== placement) return stop()
      window.addEventListener('resize', placement.align)
      layout.observe(document.documentElement, { attributes: true, attributeFilter: ['dir'] })
      for (const node of new Set([card, host, image])) {
        sizes.observe(node)
        layout.observe(node, { attributes: true, attributeFilter: ['class', 'style'] })
      }
      placement.align()
    })
    visibility.observe(image)
    placement.cleanup = () => {
      visibility.disconnect()
      stop()
    }
  }

  const icons = {
    save: 'M6 3h12a1 1 0 0 1 1 1v17l-7-4-7 4V4a1 1 0 0 1 1-1Z M9 10h6 M12 7v6',
    saving: 'M5 12h.5 M12 12h.5 M19 12h.5',
    saved: 'M4 12l5 5L20 6',
    queued: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 6v6l4 2',
    retry: 'M20 10a8 8 0 1 0 0 5 M20 4v6h-6',
  }
  function cardIndicator(button) {
    const ns = 'http://www.w3.org/2000/svg'
    const svg = document.createElementNS(ns, 'svg')
    const path = document.createElementNS(ns, 'path')
    svg.setAttribute('viewBox', '0 0 24 24')
    svg.setAttribute('aria-hidden', 'true')
    path.setAttribute('fill', 'none')
    path.setAttribute('stroke', 'currentColor')
    path.setAttribute('stroke-width', '2')
    path.setAttribute('stroke-linecap', 'round')
    path.setAttribute('stroke-linejoin', 'round')
    svg.append(path)
    const caption = element('span')
    caption.setAttribute('aria-live', 'polite')
    button.append(svg, caption)
    return (state, text) => {
      button.dataset.state = state
      path.setAttribute('d', icons[state])
      button.title = caption.textContent = text
    }
  }

  // Keep pairing state off the page and discard it with each removed card.
  // YouTube may replace a thumbnail while its save is pending.
  const cardStates = new WeakMap()
  let scannedUrl
  // Long feeds change constantly. Pass the changed cards to leave the rest alone.
  function cards(changed) {
    if (!feedPage() && !/^\/(results|channel\/|user\/|c\/|@)/.test(location.pathname)) {
      scannedUrl = null
      return
    }
    // Another page can reuse cards that did not change while it was hidden.
    const scan =
      changed && scannedUrl === location.href ? changed : document.querySelectorAll(cardSelector)
    scannedUrl = location.href
    const pairing = { key: keyNow(), id: pairingId() }
    for (const card of scan) {
      if (!card.isConnected || card.parentElement?.closest(cardSelector) || card.closest('a'))
        continue
      const videoId = () => {
        if (card.closest(otherCards) || card.querySelector(otherCards)) return null
        const anchor = card.querySelector(
          'a#video-title,a#video-title-link,a[href*="/watch?"],a[href*="/shorts/"]',
        )
        // Mixes and playlists in a feed link to their first video.
        if (feedPage() && anchor?.search && new URLSearchParams(anchor.search).has('list'))
          return null
        return resultId(anchor)
      }
      const id = videoId()
      const previous = cardStates.get(card)
      const old = previous?.button
      const mounted = card.querySelector('.yt-recs-card')
      if (mounted && mounted !== old) mounted.remove()
      const samePairing = previous && previous.key === pairing.key && previous.id === pairing.id
      if (samePairing && previous.videoId === id) {
        placeBookmark(card, old)
        continue
      }
      clearPlacement(old)
      old?.remove()
      if (!id) {
        // Keep the detached button through a redraw, but never across libraries.
        if (!samePairing) cardStates.delete(card)
        continue
      }
      const button = document.createElement('button')
      let rejected
      const state = { button, videoId: id, ...pairing }
      cardStates.set(card, state)
      button.className = 'yt-recs-card'
      button.type = 'button'
      button.dataset.id = id
      const indicate = cardIndicator(button)
      indicate('save', label)
      button.addEventListener('click', async (event) => {
        event.stopPropagation()
        event.preventDefault()
        if (!event.isTrusted || button.disabled || !card.isConnected || videoId() !== id) return
        const stored = keyNow()
        const key = stored === rejected || !portOf(stored) ? connect() : stored
        if (!key || videoId() !== id) return
        // First use may have paired this button while the prompt was open.
        const generation = pairingId()
        Object.assign(state, { key, id: generation })
        const paired = () => key === keyNow() && generation === pairingId()
        const finish = (outcome, text) => {
          if (!paired() || cardStates.get(card) !== state) return
          // Retain the outcome on the original button. Only show it when the
          // card has a verified link to the same video again.
          if (videoId() !== id) {
            clearPlacement(button)
            button.remove()
          }
          indicate(outcome, text)
        }
        rejected = undefined
        button.disabled = true
        indicate('saving', 'Saving…')
        try {
          const title = card.querySelector('#video-title,#video-title-link,h3')?.textContent || ''
          const added = await save(key, id, Array.from(title.trim()).slice(0, 250).join(''))
          finish(added === null ? 'queued' : 'saved', message(added))
        } catch (status) {
          if (status === 401) rejected = key
          finish('retry', notice(status) + ' · Retry')
        } finally {
          button.disabled = false
          if (!paired()) cards()
        }
      })
      placeBookmark(card, button)
    }
  }

  // Remember successful ratings in this tab when automatic lookups are off.
  const rated = new Set()
  function hideRated(state, key) {
    if (key !== keyNow()) return
    rated.add(state.id)
    if (rated.size > 500) rated.delete(rated.values().next().value)
    if (current === state) {
      state.panel.hidden = true
      state.host.hidden = true
    }
  }
  function element(type, text) {
    const node = document.createElement(type)
    if (text) node.textContent = text
    return node
  }

  function movable(state, bar) {
    const { host, panel } = state
    let drag,
      preventClick = false
    let position = GM_getValue('barPosition', null)
    const bound = (v, size, available) => Math.max(6, Math.min(v, available - size - 6))
    function layout() {
      if (host.hidden) return
      if (Number.isFinite(position?.x) && Number.isFinite(position?.y)) {
        host.style.left = bound(position.x, host.offsetWidth, innerWidth) + 'px'
        host.style.top = bound(position.y, host.offsetHeight, innerHeight) + 'px'
        host.style.right = host.style.bottom = 'auto'
      } else {
        host.style.left = host.style.top = host.style.bottom = host.style.right = ''
      }
      if (panel.hidden) return
      const r = bar.getBoundingClientRect()
      const above = r.top > innerHeight - r.bottom
      panel.style.maxHeight = Math.max(60, (above ? r.top : innerHeight - r.bottom) - 16) + 'px'
      panel.style.left = bound(r.right - panel.offsetWidth, panel.offsetWidth, innerWidth) + 'px'
      panel.style.top = (above ? r.top - panel.offsetHeight - 7 : r.bottom + 7) + 'px'
    }
    bar.addEventListener('pointerdown', (e) => {
      if (!e.isTrusted || e.button !== 0 || !e.isPrimary) return
      const rect = host.getBoundingClientRect()
      preventClick = false
      drag = { id: e.pointerId, x: e.clientX, y: e.clientY, left: rect.left, top: rect.top }
      e.target.setPointerCapture(e.pointerId)
    })
    bar.addEventListener('pointermove', (e) => {
      if (drag?.id !== e.pointerId) return
      const dx = e.clientX - drag.x,
        dy = e.clientY - drag.y
      if (!preventClick && Math.hypot(dx, dy) < 6) return
      preventClick = true
      position = { x: drag.left + dx, y: drag.top + dy }
      layout()
    })
    function finish(e) {
      if (drag?.id !== e.pointerId) return
      drag = null
      if (preventClick) GM_setValue('barPosition', { x: host.offsetLeft, y: host.offsetTop })
    }
    for (const event of ['pointerup', 'pointercancel', 'lostpointercapture'])
      bar.addEventListener(event, finish)
    bar.addEventListener(
      'click',
      (e) => {
        if (preventClick && e.detail) {
          e.preventDefault()
          e.stopImmediatePropagation()
        }
        preventClick = false
      },
      true,
    )
    state.reset = () => {
      position = null
      layout()
    }
    const observer = new ResizeObserver(layout)
    observer.observe(bar)
    observer.observe(panel)
    window.addEventListener('resize', layout)
    state.cleanup = () => {
      observer.disconnect()
      window.removeEventListener('resize', layout)
    }
    state.layout = layout
    layout()
  }

  function tagEditor(state, container, run) {
    const input = element('input'),
      matches = element('div'),
      hint = element('small')
    input.placeholder = 'Tags, separated by commas'
    input.setAttribute('aria-label', 'Tags')
    input.autocomplete = 'off'
    matches.className = 'options'
    let timer,
      revision = 0
    const tags = () =>
      input.value
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean)
    function clear() {
      revision++
      clearTimeout(timer)
      matches.replaceChildren()
      hint.textContent = ''
    }
    input.addEventListener('input', () => {
      clear()
      const prefix = input.value.split(',').at(-1).trim()
      syncPairing()
      if (state !== current) return
      const key = state.key,
        version = revision
      if (!prefix || prefix.length > 60 || !portOf(key)) return
      const valid = () =>
        revision === version &&
        state === current &&
        state.id === currentVideoId() &&
        key === keyNow() &&
        !state.panel.hidden
      timer = setTimeout(async () => {
        if (!valid()) return
        try {
          const result = await send(key, 'action', { action: 'tag_suggestions', prefix })
          if (!valid()) return
          const previous = input.value
            .split(',')
            .slice(0, -1)
            .map((t) => t.trim())
            .filter(Boolean)
          for (const tag of result.tags) {
            if (previous.some((t) => t.toLowerCase() === tag.toLowerCase())) continue
            const chip = element('button', tag)
            chip.addEventListener('click', (e) => {
              if (!e.isTrusted || !valid()) return
              input.value = [...previous, tag, ''].join(', ')
              clear()
              input.focus()
            })
            matches.append(chip)
          }
        } catch (status) {
          if (valid())
            hint.textContent =
              status === 403 ? 'Enable Search existing tag names for suggestions.' : notice(status)
        }
      }, 180)
    })
    const add = element('button', 'Add tags')
    function submit(e) {
      if (!e.isTrusted || !tags().length) return
      clear()
      const draft = input.value
      run('tag', async (key) => {
        await action(key, state.id, 'tag', { tags: tags() })
        if (input.value === draft) input.value = ''
        return 'Tags added'
      })
    }
    add.addEventListener('click', submit)
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) submit(e)
    })
    container.append(input, matches, hint, add)
    state.clearTags = clear
  }

  function controls(state, root) {
    const { host, id, button, panel } = state
    const bar = element('div'),
      toggle = element('button', 'Rate ▴')
    bar.className = 'bar'
    bar.title = 'Drag to move'
    toggle.setAttribute('aria-label', 'Ratings and actions')
    toggle.setAttribute('aria-expanded', 'false')
    bar.append(button, toggle)
    panel.hidden = true
    panel.className = 'panel'
    panel.setAttribute('role', 'group')
    panel.setAttribute('aria-label', 'Video actions')
    const title = element('strong', titleFor(id) || id)
    const message = element('small')
    const permission = element('small')
    message.setAttribute('role', 'status')
    state.permission = (name) => {
      permission.textContent = notice(403, name)
    }
    const ratings = element('div'),
      tools = element('div'),
      tags = element('div')
    ratings.className = 'ratings'
    tools.className = 'options'
    panel.append(title, ratings, tools, message, permission, tags)
    function show(open) {
      panel.hidden = !open
      toggle.setAttribute('aria-expanded', String(open))
      if (open) title.textContent = titleFor(id) || id
      else state.clearTags()
      state.layout()
    }
    toggle.addEventListener('click', (e) => {
      if (e.isTrusted) show(panel.hidden)
    })
    root.addEventListener('keydown', (e) => {
      e.stopPropagation()
      if (e.key === 'Escape') {
        show(false)
        toggle.focus()
      }
    })
    state.busy = (on) => {
      panel.setAttribute('aria-busy', String(on))
      for (const action of root.querySelectorAll('button')) action.disabled = on
    }
    const run = async (name, fn) => {
      syncPairing()
      if (button.disabled || current !== state || currentVideoId() !== id) return
      const key = portOf(state.key) ? state.key : connect()
      if (!key || key !== keyNow() || current !== state || currentVideoId() !== id) return
      state.busy(true)
      permission.textContent = ''
      message.textContent = name === 'permissions' ? 'Checking…' : 'Saving…'
      try {
        message.textContent = await fn(key)
      } catch (status) {
        message.textContent = notice(status, name)
      } finally {
        state.busy(false)
      }
    }
    function add(parent, text, fn) {
      const node = element('button', text)
      node.addEventListener('click', (e) => {
        if (!e.isTrusted) return
        syncPairing()
        if (!button.disabled && current === state && id === currentVideoId()) fn()
      })
      parent.append(node)
      return node
    }
    for (const label of ['Like', 'Neutral', 'Dislike']) {
      add(ratings, label, () =>
        run('rate', async (key) => {
          const result = await action(key, id, 'save_rate', {
            rating: label.toLowerCase(),
            title: titleFor(id),
          })
          if (result?.ok !== true) throw 502
          resumeTracking(key, id)
          if (enabled('offline') && key === keyNow()) GM_deleteValue(pending(id))
          hideRated(state, key)
          return 'Rated'
        }),
      )
    }
    add(tools, 'Watched', () =>
      run('watched', async (key) => {
        await action(key, id, 'watched')
        return 'Marked watched'
      }),
    )
    for (const [actionName, caption] of [
      ['group', 'Group'],
      ['details', 'Rating & comment'],
      ['resume', 'Resume'],
    ]) {
      add(tools, caption, () => menu(actionName))
    }
    add(tools, 'Check key', () =>
      run('permissions', async (key) => {
        const result = await send(key, 'action', { action: 'permissions' })
        if (!Array.isArray(result?.scopes) || !result.name) throw 502
        const allowed = result.scopes.map((scope) => grants[scope] || scope)
        return (
          result.name +
          ' · ' +
          (allowed.length ? ['Save', ...allowed].join(' · ') : 'Save only') +
          '. Edit permissions in Library tools → YouTube companion.'
        )
      }),
    )
    add(tools, 'Block channel', () =>
      run('block_channel', async (key) => {
        const before = consentState()
        const detected = channelFor(id)
        const channel =
          detected ||
          prompt(
            'Channel ID unavailable. Paste the 24-character YouTube channel ID (UC…), or cancel and reload the video.',
          )?.trim()
        if (!channel) return 'Cancelled'
        if (!/^UC[A-Za-z0-9_-]{22}$/.test(channel)) return 'Enter a valid YouTube channel ID.'
        if (
          !confirm(
            'Block future recommendations from ' +
              channel +
              '? Saved videos stay in the library. Remove the rule in Preferences to unblock.',
          )
        )
          return 'Cancelled'
        await new Promise((resolve) => setTimeout(resolve, 0))
        if (
          state !== current ||
          id !== currentVideoId() ||
          before.id !== state.playback.pairing ||
          key !== before.key ||
          !stillCurrent(before) ||
          (detected && channelFor(id) !== detected)
        )
          return 'Video or library changed. Try again.'
        const result = await send(key, 'action', { action: 'block_channel', channel_id: channel })
        if (result?.ok !== true) throw 502
        return 'Channel blocked in Preferences'
      }),
    )
    tagEditor(state, tags, run)
    const visibility = add(panel, 'Hide rated videos', () => {
      if (!portOf(keyNow()) && !connect()) return
      toggleOption('status')
    })
    visibility.setAttribute('aria-pressed', String(enabled('status')))
    add(panel, 'Dismiss', () => {
      host.hidden = true
      show(false)
    })
    root.append(bar, panel)
    movable(state, bar)
    state.show = show
  }

  let current
  let lastUrl
  const label = 'Save to media-recs'
  function render(force = false) {
    lastUrl = location.href
    const id = currentVideoId()
    if (current?.id === id && current.host.isConnected && force !== true) return
    // Panel redraws must not release a pending write or a manual restart.
    const pairing = pairingId()
    const playbackState =
      current?.id === id && current.key === keyNow() && current.playback.pairing === pairing
        ? current.playback
        : { pairing }
    current?.cleanup()
    current?.host.remove()
    current = null
    if (!id) return
    const host = element('div')
    host.id = 'yt-recs-companion'
    const root = host.attachShadow({ mode: 'closed' })
    const style = element('style')
    style.textContent = `
      :host { all:initial;position:fixed;right:16px;bottom:max(74px,env(safe-area-inset-bottom));z-index:2147483646;color:#17292a;font:14px/1.4 system-ui,sans-serif }
      :host([hidden]),[hidden]{display:none!important}
      *{box-sizing:border-box}
      .bar,.panel{box-shadow:0 5px 20px #10182836;border:1px solid #ffffff60}
      .bar{display:flex;max-width:calc(100vw - 28px);border-radius:24px;overflow:hidden;background:#105e47;touch-action:none;user-select:none}
      button,input{font:inherit}
      button{padding:8px 10px;font-weight:600;border:0;background:#edf2f1;color:#153b35;border-radius:12px;cursor:pointer;overflow-wrap:anywhere}
      .bar button{background:#105e47;color:white;padding:11px 15px;border-radius:0;touch-action:none}
      .bar button:last-child{background:#0c4939;white-space:nowrap}
      button:hover{filter:brightness(.9)}
      button:focus-visible{outline:3px solid #53cdb2;outline-offset:-3px}
      button:disabled{cursor:progress}
      .bar button[data-error]{background:#922b20}
      .panel{position:fixed;width:min(320px,calc(100vw - 16px));padding:14px;background:white;border-radius:18px;overflow:auto;overscroll-behavior:contain}
      strong{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
      .ratings,.options{display:flex;gap:5px;flex-wrap:wrap;margin:9px 0}
      .ratings button{flex:auto}
      .ratings button:first-child,button[aria-pressed=true]{background:#116448;color:white}
      .ratings button:last-child{background:#ffe3dd;color:#912d21}
      .options button,.panel>button{font-size:12px}
      .panel>button{margin:10px 4px 0 0}
      .panel>button[aria-pressed=true]:before{content:"✓ "}
      .panel[aria-busy="true"] button{opacity:.65}
      input{width:100%;border:1px solid #95a9a5;border-radius:9px;padding:8px}
      small:not(:empty){display:block;margin:7px 0}
    `
    const button = element('button', label)
    button.setAttribute('aria-live', 'polite')
    root.append(style)
    const key = keyNow()
    const checking = enabled('status') && portOf(key) && force !== true
    host.hidden = Boolean(checking || (!enabled('status') && rated.has(id) && force !== true))
    document.body.append(host)
    const state = (current = {
      host,
      id,
      key,
      button,
      playback: playbackState,
      panel: element('div'),
    })
    controls(state, root)
    if (force === true) state.show(true)
    if (checking) {
      const valid = () => current === state && keyNow() === key && id === currentVideoId()
      action(key, id, 'status')
        .then((result) => {
          if (!valid()) return
          if (result.rated === true) {
            hideRated(state, key)
            return
          }
          rated.delete(id)
          if (result.saved) button.textContent = '✓ Already saved'
          host.hidden = false
          // The bar was hidden during setup. Position it before the first visible frame.
          state.layout()
        })
        .catch((status) => {
          if (!valid()) return
          // A revoked grant invalidates the cached decision. A transient failure does not.
          if (status === 403) {
            rated.delete(id)
            state.permission('status')
          }
          host.hidden = rated.has(id)
          state.layout()
        })
    }
    let reconnect = false

    button.addEventListener('click', async (event) => {
      if (!event.isTrusted || button.disabled) return
      if (id !== currentVideoId()) return render()
      syncPairing()
      if (current !== state) return
      const stored = state.key
      const key = reconnect || !portOf(stored) ? connect() : stored
      if (!key || id !== currentVideoId()) return
      reconnect = false
      state.busy(true)
      button.removeAttribute('data-error')
      button.textContent = 'Saving…'
      try {
        const added = await save(key, id)
        button.textContent = message(added)
      } catch (status) {
        button.setAttribute('data-error', '')
        reconnect = status === 401
        button.textContent = reconnect
          ? 'Reconnect media-recs'
          : status
            ? 'Save failed · Retry'
            : 'Check media-recs is running · Retry'
      } finally {
        state.busy(false)
      }
    })
  }

  GM_registerMenuCommand('Connect media-recs', () => {
    if (connect()) {
      current?.host.remove()
      render()
    }
  })
  GM_registerMenuCommand('Forget media-recs key', () => {
    if (!pair('')) return
    current?.host.remove()
    render()
  })
  for (const [name, caption] of Object.entries({
    status: 'Check saved status',
    details: 'Show rating and comment',
    rate: 'Rate video',
    tag: 'Add tags',
    group: 'Add to group',
    resume: 'Resume playback',
    restart: 'Restart playback',
  })) {
    GM_registerMenuCommand('media-recs · ' + caption, () => menu(name))
  }
  GM_registerMenuCommand('media-recs · Show video controls', () => render(true))
  GM_registerMenuCommand('media-recs · Reset button position', () => {
    GM_setValue('barPosition', null)
    current?.reset()
  })
  for (const [name, caption] of Object.entries(options)) {
    GM_registerMenuCommand('media-recs · ' + caption, () => toggleOption(name))
  }
  async function toggleOption(name) {
    const caption = name === 'status' ? 'check saved status and hide rated videos' : options[name]
    const before = consentState()
    if (!portOf(before.key)) return alert('Connect media-recs first.')
    const on = before.settings[name] === true
    if (
      !confirm(
        (on ? 'Disable ' : 'Enable ') +
          caption +
          (name === 'watched' && !on ? ' and clear their saved positions' : '') +
          '? ' +
          (name === 'offline'
            ? 'Stores up to 100 video IDs and titles in this browser. Retries while YouTube is open. Disabling discards pending saves.'
            : 'Sends opened video IDs to your local app automatically. Requires the corresponding key permission.'),
      )
    )
      return
    // Let storage changes from other tabs reach this tab after the modal dialog.
    await new Promise((resolve) => setTimeout(resolve, 0))
    if (!stillCurrent(before)) return
    const settings = { ...before.settings, revision: crypto.randomUUID(), [name]: !on }
    if (name === 'offline') settings.queueId = on ? '' : crypto.randomUUID()
    GM_setValue('optIns:' + before.id, settings)
    if (name === 'offline' && on) discard(before.settings.queueId)
    current?.host.remove()
    render()
  }
  GM_registerMenuCommand('media-recs · Retry queued saves', () => {
    if (retry) retry.retryAt = 0
    flush()
  })
  setInterval(flush, 10000)
  setInterval(() => playback(), 15000)
  document.addEventListener('ended', (event) => playback(true, event.target), true)
  document.addEventListener('pause', (event) => playback(false, event.target), true)
  render()
  cards()
  // Collect outermost cards. Return false when a change can affect all of them.
  function collectCards(record, changed) {
    if (record.attributeName === 'dir') return false
    const add = (node) => {
      for (let card = node; card; card = card.parentElement?.closest(cardSelector)) node = card
      changed.add(node)
    }
    const card = record.target.closest(cardSelector)
    if (card) add(card)
    else {
      for (const node of record.addedNodes) {
        if (node.nodeType !== Node.ELEMENT_NODE) continue
        if (node.matches(cardSelector)) add(node)
        else node.querySelectorAll(cardSelector).forEach(add)
      }
    }
    return true
  }
  let pendingCards = false
  let changedCards = new Set()
  new MutationObserver((records) => {
    // Removed cards are no longer reachable from cards(). Release observers
    // even when navigation to a player suppresses the next card scan.
    if (!nativeAnchors) {
      for (const record of records) {
        for (const node of record.removedNodes) {
          if (node.nodeType !== Node.ELEMENT_NODE || node.isConnected) continue
          clearPlacement(node)
          for (const button of node.getElementsByClassName('yt-recs-card')) clearPlacement(button)
        }
      }
    }
    if (currentVideoId()) {
      // Feeds stay in the page behind a player. Check every card on return.
      scannedUrl = null
      return
    }
    if (changedCards && !records.every((record) => collectCards(record, changedCards)))
      changedCards = null
    if (pendingCards) return
    pendingCards = true
    setTimeout(() => {
      const changed = changedCards
      pendingCards = false
      changedCards = new Set()
      cards(changed)
    }, 500)
  }).observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ['href', 'dir'],
  })
  for (const name of ['yt-navigate-finish', 'yt-page-data-updated', 'popstate', 'pageshow']) {
    window.addEventListener(name, render, true)
  }
  // Some Shorts and Music routes change the URL without a navigation event.
  setInterval(() => {
    syncPairing()
    if (lastUrl !== location.href || (current && !current.host.isConnected)) render()
  }, 1000)
})()
