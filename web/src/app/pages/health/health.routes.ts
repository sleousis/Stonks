import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Dashboard'),
    loadComponent: () => import('./health.page').then((m) => m.HealthPage),
  },
] satisfies Routes;
