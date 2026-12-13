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

export function completedLabel(type) {
  if (type in mediaGroups['Books & reading']) return 'Read'
  if (type in mediaGroups.Audio) return 'Listened'
  if (type in mediaGroups.Screen) return 'Watched'
  return 'Completed'
}

export const channelIdPattern = /^UC[A-Za-z0-9_\x2d]{22}$/
