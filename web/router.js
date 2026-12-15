import { createRouter, createWebHashHistory } from 'vue-router'
import LibraryList from './components/LibraryList.vue'
import ItemDetail from './components/ItemDetail.vue'
import { mediaPages } from './media'

export function libraryRouter(history = createWebHashHistory()) {
  return createRouter({
    history,
    sensitive: true,
    routes: [
      { path: '/pair', name: 'pair', component: LibraryList },
      { path: '/', name: 'home', component: LibraryList },
      {
        path: '/media/:type(' + Object.keys(mediaPages).join('|') + ')',
        name: 'media',
        component: LibraryList,
      },
      { path: '/item/:id([1-9]\\d{0,15})', name: 'item', component: ItemDetail, props: true },
      { path: '/:pathMatch(.*)*', redirect: '/' },
    ],
  })
}
