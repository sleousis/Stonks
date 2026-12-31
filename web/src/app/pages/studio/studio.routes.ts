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
    // What the assistant suggested, before and after (REQ-FLOW-AI-1).
    path: 'suggestion/:id',
    title: msg('A suggestion'),
    loadComponent: () => import('./suggestion.page').then((m) => m.SuggestionPage),
  },
  {
    // A copy another member sent, opened from its link (REQ-FLOW-SHARE-2).
    path: 'copy/:token',
    title: msg('A strategy for you'),
    loadComponent: () => import('./copy.page').then((m) => m.CopyPage),
  },
  {
    path: ':id',
    title: msg('Studio draft'),
    loadComponent: () => import('./draft.page').then((m) => m.DraftPage),
    canDeactivate: [(page: DraftPage) => page.canLeave()],
  },
] satisfies Routes;
