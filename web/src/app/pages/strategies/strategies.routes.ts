import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Strategies'),
    loadComponent: () => import('./strategies.page').then((m) => m.StrategiesPage),
  },
  {
    // Model versions across strategies, admins only (moved from /ops/models).
    // Before `:id`, so "models" is never read as a strategy id.
    path: 'models',
    pathMatch: 'full',
    canActivate: [adminGuard],
    title: msg('Model versions'),
    loadComponent: () => import('./models.page').then((m) => m.ModelsPage),
  },
  {
    path: ':id/tearsheet',
    title: msg('Tear sheet'),
    loadComponent: () => import('./tearsheet.page').then((m) => m.TearsheetPage),
  },
  {
    path: ':id',
    title: msg('Strategy'),
    loadComponent: () => import('./strategy-detail.page').then((m) => m.StrategyDetailPage),
  },
] satisfies Routes;
