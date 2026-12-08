import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Charts'),
    loadComponent: () => import('./chart.page').then((m) => m.ChartPage),
  },
  {
    path: ':ticker',
    title: msg('Chart'),
    loadComponent: () => import('./chart.page').then((m) => m.ChartPage),
  },
] satisfies Routes;
