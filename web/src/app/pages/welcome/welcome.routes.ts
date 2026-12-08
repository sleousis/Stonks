import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Get set up'),
    loadComponent: () => import('./welcome.page').then((m) => m.WelcomePage),
  },
] satisfies Routes;
