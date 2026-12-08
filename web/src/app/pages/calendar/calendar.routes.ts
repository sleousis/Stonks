import type { Routes } from '@angular/router';
import { msg } from '../../core/i18n/translate';

export default [
  {
    path: '',
    title: msg('Calendar'),
    loadComponent: () => import('./calendar.page').then((m) => m.CalendarPage),
  },
] satisfies Routes;
