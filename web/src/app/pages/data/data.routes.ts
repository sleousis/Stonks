import type { Routes } from '@angular/router';

import { adminGuard } from '../../core/auth/auth.guards';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Data'),
    loadComponent: () => import('./data.page').then((m) => m.DataPage),
  },
  {
    // The in-app backfill (docs/backfill.md): its status and controls need operations.run.
    path: 'backfill',
    canActivate: [adminGuard],
    title: msg('Backfill'),
    loadComponent: () => import('./backfill.page').then((m) => m.BackfillPage),
  },
  {
    // A person reads figures from the filings (docs/edgar.md): needs operations.run.
    path: 'filing-review',
    canActivate: [adminGuard],
    title: msg('Filing review'),
    loadComponent: () => import('./filing-review.page').then((m) => m.FilingReviewPage),
  },
] satisfies Routes;
