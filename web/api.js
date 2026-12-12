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
