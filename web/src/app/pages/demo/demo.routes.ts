import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Demo portfolio'),
    loadComponent: () => import('./demo.page').then((m) => m.DemoPage),
  },
] satisfies Routes;
