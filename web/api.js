// The owner key stays in the Authorization header, including downloads and images.
export async function request(key, path, method = 'GET', body, { signal, binary = false } = {}) {
  const response = await fetch(path, {
    method,
    signal,
    headers: { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    const error = new Error(
      typeof data.detail === 'string'
        ? data.detail
        : data.detail?.[0]?.msg || 'Request failed (' + response.status + ').',
    )
    error.status = response.status
    throw error
  }
  if (response.status === 204) return null
  return binary ? response.blob() : response.json()
}

// Bind credentials once. A delayed file read must never submit under a later key.
export function sessionApi(key, session, expire) {
  return async (path, method, body, options = {}) => {
    session.throwIfAborted()
    const signal = options.signal ? AbortSignal.any([session, options.signal]) : session
    try {
      const result = await request(key, path, method, body, { ...options, signal })
      session.throwIfAborted()
      return result
    } catch (error) {
      // Panel reads and binary downloads run outside the page lifecycle and its 401 handler.
      if ((options.binary || options.standalone) && error.status === 401 && !signal.aborted)
        expire(error)
      throw error
    }
  }
}
