import type { Routes } from '@angular/router';

/** Public: the notices a stranger accepts before an account exists. */
export default [
  { path: '', pathMatch: 'full', redirectTo: 'terms' },
  {
    path: ':kind',
    title: 'Notices',
    loadComponent: () => import('./legal.page').then((m) => m.LegalPage),
  },
] satisfies Routes;
