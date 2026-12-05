import type { Routes } from '@angular/router';

export default [
  {
    path: '',
    title: 'Portfolios',
    loadComponent: () => import('./portfolios.page').then((m) => m.PortfoliosPage),
  },
] satisfies Routes;
