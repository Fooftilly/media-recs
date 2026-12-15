// Never infer aired episodes from a season total or fill gaps in a provider response.
function aired(date, today) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || date >= today) return false
  const stamp = Date.parse(date)
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === date
}

export function catalog(rows) {
  const entries = new Map()
  for (const row of rows) {
    if (!Number.isInteger(row.number) || row.number < 1 || row.number > 99999) continue
    // Ambiguous numbering is not a safe basis for marking a range.
    entries.set(row.number, entries.has(row.number) ? null : row)
  }
  return [...entries.values()].filter(Boolean).sort((a, b) => a.number - b.number)
}

function key(s, e) {
  return s * 100000 + e
}

export function progress(screen, loaded, today = new Date().toISOString().slice(0, 10)) {
  const watched = new Set((screen.watched_episodes || []).map(([s, e]) => key(s, e)))
  const counts = new Map((screen.seasons || []).map((s) => [s.number, s.count]))
  const seasons = [...new Set([...counts.keys(), ...loaded.keys()])].sort((a, b) => a - b)

  function next() {
    let partial = false
    let previous = 0
    for (const s of seasons) {
      if (!s) continue
      if (s !== previous + 1) partial = true
      previous = s
      const count = counts.get(s)
      const rows = loaded.get(s)
      if (rows) {
        if (rows.length !== count || rows.some((row, i) => row.number !== i + 1)) partial = true
        for (const row of rows) {
          if (watched.has(key(s, row.number))) continue
          if (aired(row.air_date, today))
            return { season: s, episode: row.number, partial, estimated: false }
          partial = true
        }
      } else {
        if (!count) partial = true
        for (let e = 1; e <= count; e++)
          if (!watched.has(key(s, e))) return { season: s, episode: e, partial, estimated: true }
      }
    }
    return null
  }

  function preview(season, through, earlier) {
    const pairs = []
    const ranges = []
    let confirmNumbers = false
    let partial = false
    const first = earlier && season > 0 ? 1 : season
    for (let s = first; s <= season; s++) {
      const rows = loaded.get(s)
      const count = counts.get(s)
      const end = s === season ? through : null
      if (!rows && !count && !end)
        return { error: 'Missing season or episode count. Choose a single known range instead.' }
      if (end && !rows && count && end > count)
        return {
          error:
            'The episode exceeds the saved season count. Use the individual control for an unlisted episode.',
        }
      if (rows && end && !rows.some((r) => r.number === end))
        return { error: 'Choose an episode number listed by the provider.' }
      const numbers = rows
        ? rows
            .filter((r) => (!end || r.number <= end) && aired(r.air_date, today))
            .map((r) => r.number)
        : null
      if (
        rows &&
        (!count || numbers.length !== (end || count) || numbers.some((n, i) => n !== i + 1))
      )
        partial = true
      const limit = numbers ? numbers.length : end || count
      let last
      for (let i = 0; i < limit; i++) {
        const e = numbers ? numbers[i] : i + 1
        if (watched.has(key(s, e))) continue
        if (!rows) confirmNumbers = true
        if (watched.size + pairs.length >= 20000)
          return { error: 'Episode tracking limit reached. Choose a smaller range.' }
        pairs.push([s, e])
        if (last && last.end + 1 === e) last.end = e
        else {
          last = { season: s, start: e, end: e }
          ranges.push(last)
        }
      }
    }
    if (!pairs.length)
      return { error: 'No new episodes to mark. Check watched numbers and release dates.' }
    return { pairs, ranges, confirmNumbers, partial }
  }
  return { next: next(), preview }
}
