import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Universes'),
    loadComponent: () => import('./universes.page').then((m) => m.UniversesPage),
  },
  {
    path: ':id',
    title: msg('Universe'),
    loadComponent: () => import('./universe-detail.page').then((m) => m.UniverseDetailPage),
  },
] satisfies Routes;
