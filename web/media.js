export const mediaGroups = {
  Screen: { video: 'Video', film: 'Film', documentary: 'Documentary', tv_show: 'TV show' },
  'Books & reading': {
    book: 'Book',
    paper: 'Paper',
    article: 'Article',
    online_text: 'Online text',
  },
  Audio: { music: 'Music', podcast: 'Podcast' },
  'Learning & more': { course: 'Course', web: 'Web page', other: 'Other' },
}
export const mediaLabels = Object.assign(
  { reading: 'Books & reading' },
  ...Object.values(mediaGroups),
)

export const itemTitle = (item) => item.title || item.metadata?.title || item.url || ''

export function completedLabel(type) {
  if (type === 'reading' || type in mediaGroups['Books & reading']) return 'Read'
  if (type in mediaGroups.Audio) return 'Listened'
  if (type in mediaGroups.Screen) return 'Watched'
  return 'Completed'
}

// Web publishers and YouTube channels share the stored source fields.
export function publisherFields(item) {
  const label = item.youtube_id ? 'Channel' : 'Publisher'
  return [
    ['channel', label],
    ['channel_id', label + ' ID'],
  ].filter(
    ([key]) =>
      item.youtube_id ||
      item.url ||
      item.metadata?.[key] != null ||
      key in (item.corrections || {}),
  )
}

export const channelIdPattern = /^UC[A-Za-z0-9_\x2d]{22}$/

export const mediaPages = {
  all: 'All media',
  video: 'Videos',
  film: 'Films',
  documentary: 'Documentaries',
  tv_show: 'TV shows',
  book: 'Books',
  paper: 'Papers',
  article: 'Articles',
  online_text: 'Online texts',
  music: 'Music',
  podcast: 'Podcasts',
  course: 'Courses',
  web: 'Web pages',
  other: 'Other',
  reading: 'All reading',
}
export const isScreen = (type) => ['film', 'documentary', 'tv_show'].includes(type)

export function creditLabel(type) {
  if (!type) return 'Creator or channel'
  if (type === 'video') return 'Channel'
  if (type === 'reading' || type in mediaGroups['Books & reading']) return 'Author'
  if (type === 'music') return 'Artist'
  if (type === 'film' || type === 'documentary') return 'Director'
  if (type === 'course') return 'Instructor'
  return 'Creator'
}

export function duration(seconds) {
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = Math.floor(seconds % 60)
  return [...(h ? [h, String(m).padStart(2, '0')] : [m]), String(s).padStart(2, '0')].join(':')
}
