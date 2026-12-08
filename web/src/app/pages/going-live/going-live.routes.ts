import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Going live'),
    loadComponent: () => import('./going-live.page').then((m) => m.GoingLivePage),
  },
] satisfies Routes;
