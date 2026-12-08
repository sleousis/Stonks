import type { Routes } from '@angular/router';

import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Broker connections'),
    loadComponent: () => import('./connections.page').then((m) => m.ConnectionsPage),
  },
  {
    // Before ':id', so the portal's return address is not read as an id.
    path: 'callback',
    title: msg('Finishing your connection'),
    loadComponent: () => import('./connection-callback.page').then((m) => m.ConnectionCallbackPage),
  },
  {
    // 23.17: CSV statements for brokers without an API. Before ':id' too.
    path: 'import',
    title: msg('Import a CSV statement'),
    loadComponent: () => import('./statement-import.page').then((m) => m.StatementImportPage),
  },
  {
    path: ':id',
    title: msg('Broker connection'),
    loadComponent: () => import('./connection-detail.page').then((m) => m.ConnectionDetailPage),
  },
] satisfies Routes;
