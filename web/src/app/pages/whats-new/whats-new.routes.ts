import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg("What's new"),
    loadComponent: () => import('./whats-new.page').then((m) => m.WhatsNewPage),
  },
] satisfies Routes;
