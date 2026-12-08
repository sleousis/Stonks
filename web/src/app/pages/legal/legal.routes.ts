import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

/** Public: the notices a stranger accepts before an account exists. */
export default [
  { path: '', pathMatch: 'full', redirectTo: 'terms' },
  {
    path: ':kind',
    title: msg('Notices'),
    loadComponent: () => import('./legal.page').then((m) => m.LegalPage),
  },
] satisfies Routes;
