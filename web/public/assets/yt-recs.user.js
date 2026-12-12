// ==UserScript==
// @name         yt-recs · Save from YouTube
// @namespace    https://github.com/Fooftilly/yt-recs
// @version      1.0.1
// @description  Save the current video to your local yt-recs library on click.
// @match        https://www.youtube.com/*
// @match        https://youtube.com/*
// @match        https://m.youtube.com/*
// @match        https://music.youtube.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @connect      127.0.0.1
// @noframes
// @run-at       document-idle
// ==/UserScript==

/* global GM_xmlhttpRequest, GM_getValue, GM_setValue, GM_registerMenuCommand */

// Adapted from YouTube Recs Companion 1.7.2 for the yt-recs owner app.
;(() => {
  'use strict'
  if (window.top !== window.self) return

  function currentVideoId() {
    const url = new URL(location.href)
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
        'Paste the browser key from yt-recs → Library tools → YouTube companion. Never paste your owner key.',
      )
      ?.trim()
    if (!key) return
    if (!portOf(key)) {
      window.alert('Invalid browser key. Create one in Library tools.')
      return
    }
    GM_setValue('browserKey', key)
    return key
  }

  function save(key, id) {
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
        url: 'http://127.0.0.1:' + portOf(key) + '/companion/videos',
        headers: { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' },
        anonymous: true,
        redirect: 'error',
        timeout,
        data: JSON.stringify({ video_id: id, title: titleFor(id) }),
        onerror: () => reject(),
        onabort: () => reject(),
        ontimeout: () => reject(),
        onload(response) {
          if (response.status !== 200) return reject(response.status)
          try {
            const data = JSON.parse(response.responseText)
            if (typeof data.inserted !== 'boolean') return reject()
            resolve(data.inserted)
          } catch {
            reject()
          }
        },
      })
    }).finally(() => {
      clearTimeout(timer)
      // Settle first so synchronous abort callbacks and late replies cannot change the result.
      if (expired) request?.abort?.()
    })
  }

  let current
  let lastUrl
  const label = 'Save to yt-recs'
  function render() {
    lastUrl = location.href
    const id = currentVideoId()
    if (current?.id === id && current.host.isConnected) return
    current?.host.remove()
    current = null
    if (!id) return

    const host = document.createElement('div')
    host.id = 'yt-recs-companion'
    const root = host.attachShadow({ mode: 'closed' })
    const style = document.createElement('style')
    style.textContent = `
      :host { all: initial; position: fixed; right: 16px; bottom: max(74px, env(safe-area-inset-bottom)); z-index: 2147483646; }
      button { display: flex; align-items: center; gap: 8px; padding: 11px 16px; border: 1px solid #ffffff50;
        border-radius: 24px; background: #116448; color: white; box-shadow: 0 3px 16px #0003;
        font: 600 14px/1.4 system-ui, sans-serif; cursor: pointer; max-width: calc(100vw - 32px); }
      button:hover { background: #0b5039; }
      button:focus-visible { outline: 3px solid #65d9b5; outline-offset: 3px; }
      button:disabled { cursor: progress; }
      button[data-error] { background: #922b20; }
    `
    const button = document.createElement('button')
    button.type = 'button'
    button.textContent = label
    button.setAttribute('aria-live', 'polite')
    root.append(style, button)
    document.body.append(host)
    current = { host, id }
    let reconnect = false

    button.addEventListener('click', async (event) => {
      if (!event.isTrusted || button.disabled) return
      if (id !== currentVideoId()) return render()
      const stored = GM_getValue('browserKey', '')
      const key = reconnect || !portOf(stored) ? connect() : stored
      if (!key || id !== currentVideoId()) return
      reconnect = false
      button.disabled = true
      button.removeAttribute('data-error')
      button.textContent = 'Saving…'
      try {
        const added = await save(key, id)
        button.textContent = added ? '✓ Saved to yt-recs' : '✓ Already saved'
      } catch (status) {
        button.setAttribute('data-error', '')
        reconnect = status === 401
        button.textContent = reconnect
          ? 'Reconnect yt-recs'
          : status
            ? 'Save failed · Retry'
            : 'Check yt-recs is running · Retry'
      } finally {
        button.disabled = false
      }
    })
  }

  GM_registerMenuCommand('Connect yt-recs', () => {
    if (connect()) {
      current?.host.remove()
      render()
    }
  })
  GM_registerMenuCommand('Forget yt-recs key', () => {
    GM_setValue('browserKey', '')
    current?.host.remove()
    render()
  })
  render()
  for (const name of ['yt-navigate-finish', 'yt-page-data-updated', 'popstate', 'pageshow']) {
    window.addEventListener(name, render, true)
  }
  // Some Shorts and Music routes change the URL without a navigation event.
  setInterval(() => {
    if (lastUrl !== location.href || (current && !current.host.isConnected)) render()
  }, 1000)
})()
