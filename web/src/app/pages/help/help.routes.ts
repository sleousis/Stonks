import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  { path: '', pathMatch: 'full', redirectTo: 'glossary' },
  {
    path: 'glossary',
    title: msg('Help'),
    loadComponent: () => import('./glossary.page').then((m) => m.GlossaryPage),
  },
] satisfies Routes;
