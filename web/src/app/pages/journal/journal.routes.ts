import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Journal'),
    loadComponent: () => import('./journal.page').then((m) => m.JournalPage),
  },
  {
    path: 'trades/:tradeId',
    title: msg('Trade review'),
    loadComponent: () => import('./journal-trade.page').then((m) => m.JournalTradePage),
  },
] satisfies Routes;
