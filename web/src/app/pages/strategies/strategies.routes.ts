import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';

export default [
  {
    path: '',
    title: 'Strategies',
    loadComponent: () => import('./strategies.page').then((m) => m.StrategiesPage),
  },
  {
    // Model versions across strategies, admins only (moved from /ops/models).
    // Before `:id`, so "models" is never read as a strategy id.
    path: 'models',
    pathMatch: 'full',
    canActivate: [adminGuard],
    title: 'Model versions',
    loadComponent: () => import('./models.page').then((m) => m.ModelsPage),
  },
  {
    path: ':id/tearsheet',
    title: 'Tear sheet',
    loadComponent: () => import('./tearsheet.page').then((m) => m.TearsheetPage),
  },
  {
    path: ':id',
    title: 'Strategy',
    loadComponent: () => import('./strategy-detail.page').then((m) => m.StrategyDetailPage),
  },
] satisfies Routes;
