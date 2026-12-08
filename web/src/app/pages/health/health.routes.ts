import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Dashboard'),
    loadComponent: () => import('./health.page').then((m) => m.HealthPage),
  },
  {
    // What the app runs on: host, GPU, containers, logs (platform.read).
    path: 'platform',
    title: msg('Platform'),
    loadComponent: () => import('./platform.page').then((m) => m.PlatformPage),
  },
] satisfies Routes;
