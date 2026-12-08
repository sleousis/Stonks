import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Watchlists'),
    loadComponent: () => import('./watchlists.page').then((m) => m.WatchlistsPage),
  },
] satisfies Routes;
