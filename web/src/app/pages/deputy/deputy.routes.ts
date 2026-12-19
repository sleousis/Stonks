import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

/** The deputy's only page (REQ-OPS-ABS-1): is trading on, and stop it. */
export default [
  {
    path: '',
    title: msg('Stop all trading'),
    loadComponent: () => import('./deputy.page').then((m) => m.DeputyPage),
  },
] satisfies Routes;
