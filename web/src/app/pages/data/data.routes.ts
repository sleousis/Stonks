import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';

export default [
  {
    path: '',
    title: 'Data',
    loadComponent: () => import('./data.page').then((m) => m.DataPage),
  },
  {
    // The in-app backfill (docs/backfill.md): its status and controls need operations.run.
    path: 'backfill',
    canActivate: [adminGuard],
    title: 'Backfill',
    loadComponent: () => import('./backfill.page').then((m) => m.BackfillPage),
  },
] satisfies Routes;
