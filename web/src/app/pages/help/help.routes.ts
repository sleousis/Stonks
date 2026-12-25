import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  { path: '', pathMatch: 'full', redirectTo: 'glossary' },
  {
    path: 'glossary',
    title: msg('Help'),
    loadComponent: () => import('./glossary.page').then((m) => m.GlossaryPage),
  },
  {
    path: 'runbooks',
    title: msg('When something stops'),
    loadComponent: () => import('./runbooks.page').then((m) => m.RunbooksPage),
  },
] satisfies Routes;
