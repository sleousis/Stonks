import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';
import type { DraftPage } from './draft.page';

export default [
  {
    path: '',
    title: msg('Build a strategy'),
    loadComponent: () => import('./studio.page').then((m) => m.StudioPage),
  },
  {
    path: ':id',
    title: msg('Studio draft'),
    loadComponent: () => import('./draft.page').then((m) => m.DraftPage),
    canDeactivate: [(page: DraftPage) => page.canLeave()],
  },
] satisfies Routes;
