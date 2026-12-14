import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';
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
  {
    // The written service levels and their results (REQ-OPS-OBS-9).
    path: 'service-levels',
    canActivate: [adminGuard],
    title: msg('Service levels'),
    loadComponent: () => import('./service-levels.page').then((m) => m.ServiceLevelsPage),
  },
] satisfies Routes;
