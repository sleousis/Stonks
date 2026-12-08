import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Today'),
    loadComponent: () => import('./home.page').then((m) => m.HomePage),
  },
] satisfies Routes;
