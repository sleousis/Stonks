import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Portfolios'),
    loadComponent: () => import('./portfolios.page').then((m) => m.PortfoliosPage),
  },
] satisfies Routes;
