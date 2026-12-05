import type { Routes } from '@angular/router';

export default [
  {
    path: '',
    title: 'My lists',
    loadComponent: () => import('./watchlists.page').then((m) => m.WatchlistsPage),
  },
] satisfies Routes;
