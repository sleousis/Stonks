import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Intraday engine'),
    loadComponent: () => import('./live.page').then((m) => m.LivePage),
  },
] satisfies Routes;
