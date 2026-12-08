import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Options research'),
    loadComponent: () => import('./options.page').then((m) => m.OptionsPage),
  },
] satisfies Routes;
