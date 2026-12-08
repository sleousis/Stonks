import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Screener'),
    loadComponent: () => import('./screener.page').then((m) => m.ScreenerPage),
  },
] satisfies Routes;
